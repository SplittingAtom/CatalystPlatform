//! Write uploaded batches to Parquet data files, within the upload's limits.
//!
//! Nothing here touches the catalog: files are invisible until the commit.

use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex};

use arrow_array::{Array, RecordBatch};
use iceberg::arrow::RecordBatchPartitionSplitter;
use iceberg::io::FileIO;
use iceberg::spec::{DataFile, DataFileFormat, PartitionKey, TableMetadata, TableProperties};
use iceberg::table::Table;
use iceberg::writer::base_writer::data_file_writer::DataFileWriterBuilder;
use iceberg::writer::file_writer::location_generator::{
    DefaultFileNameGenerator, DefaultLocationGenerator, LocationGenerator,
};
use iceberg::writer::file_writer::rolling_writer::RollingFileWriterBuilder;
use iceberg::writer::file_writer::ParquetWriterBuilder;
use iceberg::writer::partitioning::fanout_writer::FanoutWriter;
use iceberg::writer::partitioning::unpartitioned_writer::UnpartitionedWriter;
use iceberg::writer::partitioning::PartitioningWriter;
use uuid::Uuid;

use super::PutConfig;

/// Why a batch was not written.
#[derive(Debug, thiserror::Error)]
pub enum WriteError {
    #[error("{0}")]
    Limit(String),
    #[error("{0}")]
    Storage(#[from] iceberg::Error),
}

/// Remembers every path handed out, so a failed upload can remove its files.
#[derive(Debug, Clone)]
struct RecordingLocations {
    inner: DefaultLocationGenerator,
    paths: Arc<Mutex<Vec<String>>>,
}

impl LocationGenerator for RecordingLocations {
    fn generate_location(&self, key: Option<&PartitionKey>, file_name: &str) -> String {
        let path = self.inner.generate_location(key, file_name);
        self.paths
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .push(path.clone());
        path
    }
}

type Files =
    DataFileWriterBuilder<ParquetWriterBuilder, RecordingLocations, DefaultFileNameGenerator>;

enum Sink {
    Plain(Box<UnpartitionedWriter<Files>>),
    Partitioned {
        writer: Box<FanoutWriter<Files>>,
        splitter: Box<RecordBatchPartitionSplitter>,
        seen: HashSet<iceberg::spec::Struct>,
    },
}

/// The files of one upload.
pub struct UploadWriter {
    sink: Sink,
    paths: Arc<Mutex<Vec<String>>>,
    file_io: FileIO,
    max_bytes: usize,
    max_rows: usize,
    max_partitions: usize,
    pub rows: usize,
    pub bytes: usize,
}

const ROW_GROUP_BYTES: &str = TableProperties::PROPERTY_PARQUET_ROW_GROUP_SIZE_BYTES;

/// The table's own Parquet settings, with the row group size capped: an open
/// file buffers one row group in this server's memory.
fn parquet_properties(metadata: &TableMetadata, cap: usize) -> HashMap<String, String> {
    let mut props = metadata.properties().clone();
    let size = props
        .get(ROW_GROUP_BYTES)
        .and_then(|v| v.parse::<usize>().ok())
        .unwrap_or(cap);
    props.insert(ROW_GROUP_BYTES.to_string(), size.clamp(1, cap).to_string());
    props
}

/// Bytes a batch really holds. Decoded columns share one message buffer, so
/// `get_array_memory_size` would count that buffer once per column.
fn batch_bytes(batch: &RecordBatch) -> usize {
    batch
        .columns()
        .iter()
        .map(|c| {
            c.to_data()
                .get_slice_memory_size()
                .unwrap_or_else(|_| c.get_array_memory_size())
        })
        .sum()
}

impl UploadWriter {
    pub fn new(table: &Table, put_id: Uuid, config: &PutConfig) -> iceberg::Result<Self> {
        let metadata = table.metadata();
        let schema = metadata.current_schema().clone();
        let spec = metadata.default_partition_spec().clone();
        let paths = Arc::new(Mutex::new(Vec::new()));

        let props = parquet_properties(metadata, config.max_row_group_bytes);
        let files = DataFileWriterBuilder::new(RollingFileWriterBuilder::new(
            ParquetWriterBuilder::from_table_properties(
                &TableProperties::new(&props),
                schema.clone(),
            )?,
            config.target_file_bytes,
            table.file_io().clone(),
            RecordingLocations {
                inner: DefaultLocationGenerator::new(metadata)?,
                paths: paths.clone(),
            },
            DefaultFileNameGenerator::new(
                format!("flight-{put_id}"),
                None,
                DataFileFormat::Parquet,
            ),
        ));

        let (sink, max_bytes) = if spec.is_unpartitioned() {
            (
                Sink::Plain(Box::new(UnpartitionedWriter::new(files))),
                config.max_bytes,
            )
        } else {
            let splitter =
                RecordBatchPartitionSplitter::try_new_with_computed_values(schema, spec)?;
            let sink = Sink::Partitioned {
                writer: Box::new(FanoutWriter::new(files)),
                splitter: Box::new(splitter),
                seen: HashSet::new(),
            };
            (sink, config.max_bytes.min(config.max_partitioned_bytes))
        };
        Ok(Self {
            sink,
            paths,
            file_io: table.file_io().clone(),
            max_bytes,
            max_rows: config.max_rows,
            max_partitions: config.max_partitions,
            rows: 0,
            bytes: 0,
        })
    }

    pub async fn write(&mut self, batch: RecordBatch) -> Result<(), WriteError> {
        if batch.num_rows() == 0 {
            return Ok(());
        }
        self.rows += batch.num_rows();
        self.bytes += batch_bytes(&batch);
        if self.rows > self.max_rows {
            return Err(WriteError::Limit(format!(
                "Upload exceeds the limit of {} rows; split it into several uploads",
                self.max_rows
            )));
        }
        if self.bytes > self.max_bytes {
            return Err(WriteError::Limit(format!(
                "Upload exceeds the limit of {} MB for this table; split it into several uploads",
                self.max_bytes / super::MIB
            )));
        }
        match &mut self.sink {
            Sink::Plain(writer) => writer.write(batch).await?,
            Sink::Partitioned {
                writer,
                splitter,
                seen,
            } => {
                let parts = splitter.split(&batch)?;
                seen.extend(parts.iter().map(|(key, _)| key.data().clone()));
                if seen.len() > self.max_partitions {
                    return Err(WriteError::Limit(format!(
                        "Upload writes to more than {} partitions; split it by partition",
                        self.max_partitions
                    )));
                }
                for (key, part) in parts {
                    writer.write(key, part).await?;
                }
            }
        }
        Ok(())
    }

    /// Close every file. On an error the files are removed.
    pub async fn finish(self) -> Result<WrittenFiles, WriteError> {
        let Self {
            sink,
            paths,
            file_io,
            rows,
            bytes,
            ..
        } = self;
        let closed = close(sink).await;
        let paths = std::mem::take(&mut *paths.lock().unwrap_or_else(|e| e.into_inner()));
        let written = |data_files| WrittenFiles {
            data_files,
            paths,
            file_io,
            rows,
            bytes,
        };
        match closed {
            Ok(data_files) => Ok(written(data_files)),
            Err(e) => {
                written(vec![]).remove().await;
                Err(e.into())
            }
        }
    }

    /// Give up: close the files, so no multipart upload is left open in the
    /// bucket, then delete them.
    pub async fn abort(self) {
        if let Ok(files) = self.finish().await {
            files.remove().await;
        }
    }
}

async fn close(sink: Sink) -> iceberg::Result<Vec<DataFile>> {
    match sink {
        Sink::Plain(writer) => writer.close().await,
        Sink::Partitioned { writer, .. } => writer.close().await,
    }
}

/// Data files that are written but not yet part of the table.
pub struct WrittenFiles {
    pub data_files: Vec<DataFile>,
    paths: Vec<String>,
    file_io: FileIO,
    pub rows: usize,
    pub bytes: usize,
}

impl WrittenFiles {
    /// Delete the files. Only for uploads that certainly were not committed.
    pub async fn remove(self) {
        for path in &self.paths {
            if let Err(e) = self.file_io.delete(path).await {
                tracing::warn!("Could not delete the uncommitted file {path}: {e}");
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use arrow_array::{Int64Array, StringArray};
    use iceberg::spec::{
        FormatVersion, NestedField, PartitionSpec, PrimitiveType, Schema, SortOrder,
        TableMetadataBuilder, Transform, Type,
    };
    use iceberg::{NamespaceIdent, TableIdent};

    /// A table on the local disk with columns id (long) and region (string).
    fn table(dir: &std::path::Path, partitioned: bool) -> Table {
        let schema = Schema::builder()
            .with_fields(vec![
                NestedField::required(1, "id", Type::Primitive(PrimitiveType::Long)).into(),
                NestedField::optional(2, "region", Type::Primitive(PrimitiveType::String)).into(),
            ])
            .build()
            .unwrap();
        let mut spec = PartitionSpec::builder(schema.clone());
        if partitioned {
            spec = spec
                .add_partition_field("region", "region", Transform::Identity)
                .unwrap();
        }
        let location = dir.to_str().unwrap().to_string();
        let metadata = TableMetadataBuilder::new(
            schema,
            spec.build().unwrap(),
            SortOrder::unsorted_order(),
            location.clone(),
            FormatVersion::V2,
            HashMap::new(),
        )
        .unwrap()
        .build()
        .unwrap()
        .metadata;
        Table::builder()
            .file_io(FileIO::new_with_fs())
            .metadata(metadata)
            .identifier(TableIdent::new(
                NamespaceIdent::from_strs(["a", "b"]).unwrap(),
                "t".into(),
            ))
            .metadata_location(format!("{location}/metadata/v1.metadata.json"))
            .runtime(iceberg::Runtime::try_current().unwrap())
            .build()
            .unwrap()
    }

    fn batch(table: &Table, regions: &[&str]) -> RecordBatch {
        let schema =
            iceberg::arrow::schema_to_arrow_schema(table.metadata().current_schema()).unwrap();
        RecordBatch::try_new(
            Arc::new(schema),
            vec![
                Arc::new(Int64Array::from_iter_values(0..regions.len() as i64)),
                Arc::new(StringArray::from(regions.to_vec())),
            ],
        )
        .unwrap()
    }

    fn parquet_files(dir: &std::path::Path) -> usize {
        let Ok(entries) = std::fs::read_dir(dir) else {
            return 0;
        };
        entries
            .map(|e| e.unwrap().path())
            .map(|p| if p.is_dir() { parquet_files(&p) } else { 1 })
            .sum()
    }

    fn writer(table: &Table, config: &PutConfig) -> UploadWriter {
        UploadWriter::new(table, Uuid::new_v4(), config).unwrap()
    }

    #[tokio::test]
    async fn a_plain_table_gets_one_file_with_its_rows() {
        let dir = tempfile::tempdir().unwrap();
        let t = table(dir.path(), false);
        let mut w = writer(&t, &PutConfig::default());
        w.write(batch(&t, &["eu", "us"])).await.unwrap();
        w.write(batch(&t, &["eu"])).await.unwrap();
        let done = w.finish().await.unwrap();
        assert_eq!(
            (done.rows, done.data_files.len(), parquet_files(dir.path())),
            (3, 1, 1)
        );
        assert_eq!(done.data_files[0].record_count(), 3);
    }

    #[tokio::test]
    async fn a_partitioned_table_gets_one_file_per_partition() {
        let dir = tempfile::tempdir().unwrap();
        let t = table(dir.path(), true);
        let mut w = writer(&t, &PutConfig::default());
        w.write(batch(&t, &["eu", "us", "eu"])).await.unwrap();
        let done = w.finish().await.unwrap();
        let mut counts: Vec<u64> = done.data_files.iter().map(|f| f.record_count()).collect();
        counts.sort_unstable();
        assert_eq!(counts, vec![1, 2]);
    }

    #[tokio::test]
    async fn every_limit_is_enforced_and_abort_leaves_no_files() {
        let limits = [
            (
                false,
                PutConfig {
                    max_rows: 3,
                    ..Default::default()
                },
                "rows",
            ),
            (
                false,
                PutConfig {
                    max_bytes: 40,
                    ..Default::default()
                },
                "MB",
            ),
            (
                true,
                PutConfig {
                    max_partitioned_bytes: 40,
                    ..Default::default()
                },
                "MB",
            ),
            (
                true,
                PutConfig {
                    max_partitions: 1,
                    ..Default::default()
                },
                "partitions",
            ),
        ];
        for (partitioned, config, word) in limits {
            let dir = tempfile::tempdir().unwrap();
            let t = table(dir.path(), partitioned);
            let mut w = writer(&t, &config);
            w.write(batch(&t, &["eu"])).await.unwrap();
            let error = w.write(batch(&t, &["us", "us", "eu"])).await.unwrap_err();
            assert!(
                matches!(&error, WriteError::Limit(m) if m.contains(word)),
                "{word}: {error}"
            );
            w.abort().await;
            assert_eq!(parquet_files(dir.path()), 0, "{word}");
        }
    }

    #[tokio::test]
    async fn row_groups_stay_under_the_cap() {
        let dir = tempfile::tempdir().unwrap();
        let mut props = parquet_properties(table(dir.path(), false).metadata(), 1000);
        assert_eq!(props.remove(ROW_GROUP_BYTES).unwrap(), "1000");
    }
}
