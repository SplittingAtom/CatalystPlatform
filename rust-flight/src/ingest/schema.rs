//! Strict schema check for uploads.
//!
//! An upload must have exactly the table's columns, by name, in any order, with
//! the same Iceberg types. The refusal carries the same column diff as the REST
//! ingest API's 422 (`core/ingestion.py: SchemaDriftError`).

use std::sync::Arc;

use arrow_array::RecordBatch;
use arrow_schema::{DataType, Schema, SchemaRef, TimeUnit};
use serde::Serialize;

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct SchemaDrift {
    pub message: String,
    pub new_columns: Vec<String>,
    pub missing_columns: Vec<String>,
    pub retyped_columns: Vec<String>,
}

/// Iceberg name of an Arrow type; equal names mean a lossless conversion.
///
/// Types with no lossless match keep their Arrow name and so never match.
/// Dictionary and view types are among them on purpose: a small message can
/// expand to far more memory than the upload limits allow for.
fn iceberg_name(t: &DataType) -> String {
    match t {
        DataType::Utf8 | DataType::LargeUtf8 => "string".into(),
        DataType::Binary | DataType::LargeBinary => "binary".into(),
        DataType::FixedSizeBinary(n) => format!("fixed[{n}]"),
        DataType::Boolean => "boolean".into(),
        DataType::Int8 | DataType::Int16 | DataType::Int32 => "int".into(),
        DataType::Int64 => "long".into(),
        DataType::Float32 => "float".into(),
        DataType::Float64 => "double".into(),
        DataType::Date32 => "date".into(),
        DataType::Time64(TimeUnit::Microsecond) => "time".into(),
        DataType::Decimal128(p, s) => format!("decimal({p}, {s})"),
        DataType::Timestamp(unit, tz) => {
            let name = if tz.is_some() {
                "timestamptz"
            } else {
                "timestamp"
            };
            match unit {
                TimeUnit::Nanosecond => format!("{name}_ns"),
                _ => name.into(),
            }
        }
        DataType::List(f) | DataType::LargeList(f) => {
            format!("list<{}>", iceberg_name(f.data_type()))
        }
        DataType::Struct(fields) => {
            let inner: Vec<String> = fields
                .iter()
                .map(|f| format!("{}: {}", f.name(), iceberg_name(f.data_type())))
                .collect();
            format!("struct<{}>", inner.join(", "))
        }
        DataType::Map(entries, _) => match entries.data_type() {
            DataType::Struct(kv) if kv.len() == 2 => format!(
                "map<{}, {}>",
                iceberg_name(kv[0].data_type()),
                iceberg_name(kv[1].data_type())
            ),
            other => format!("map<{other}>"),
        },
        other => other.to_string(),
    }
}

/// `None` when `incoming` fits `table`.
fn drift(table_id: &str, table: &Schema, incoming: &Schema) -> Option<SchemaDrift> {
    let new_columns: Vec<String> = incoming
        .fields()
        .iter()
        .filter(|f| table.field_with_name(f.name()).is_err())
        .map(|f| f.name().clone())
        .collect();
    let mut missing_columns = vec![];
    let mut retyped_columns = vec![];
    for field in table.fields() {
        match incoming.field_with_name(field.name()) {
            Err(_) => missing_columns.push(field.name().clone()),
            Ok(got) => {
                let (want, got) = (
                    iceberg_name(field.data_type()),
                    iceberg_name(got.data_type()),
                );
                if want != got {
                    retyped_columns.push(format!("{} ({want} -> {got})", field.name()));
                }
            }
        }
    }
    if new_columns.is_empty() && missing_columns.is_empty() && retyped_columns.is_empty() {
        return None;
    }
    let show = |v: &[String]| {
        if v.is_empty() {
            "none".to_string()
        } else {
            v.join(", ")
        }
    };
    Some(SchemaDrift {
        message: format!(
            "Incoming data does not fit {table_id} (new columns: {}; missing columns: {}; type \
             changes: {}). Uploads never change a table: alter it through the REST API first, or \
             send its exact columns.",
            show(&new_columns),
            show(&missing_columns),
            show(&retyped_columns)
        ),
        new_columns,
        missing_columns,
        retyped_columns,
    })
}

/// Reorders and converts uploaded batches to the table's Arrow schema.
#[derive(Debug, Clone)]
pub struct Conformer {
    target: SchemaRef,
    /// For each table column, its position in the upload.
    source: Vec<usize>,
}

impl Conformer {
    /// `target` is the table's Arrow schema with Iceberg field ids.
    pub fn new(table_id: &str, target: SchemaRef, incoming: &Schema) -> Result<Self, SchemaDrift> {
        let mut names: Vec<&str> = incoming
            .fields()
            .iter()
            .map(|f| f.name().as_str())
            .collect();
        names.sort_unstable();
        if let Some(twice) = names.windows(2).find(|w| w[0] == w[1]) {
            return Err(SchemaDrift {
                message: format!("Incoming data has the column {:?} more than once", twice[0]),
                new_columns: vec![twice[0].to_string()],
                missing_columns: vec![],
                retyped_columns: vec![],
            });
        }
        if let Some(d) = drift(table_id, &target, incoming) {
            return Err(d);
        }
        let source = target
            .fields()
            .iter()
            .map(|f| {
                incoming
                    .index_of(f.name())
                    .expect("drift() found every column")
            })
            .collect();
        Ok(Self { target, source })
    }

    pub fn conform(&self, batch: &RecordBatch) -> Result<RecordBatch, String> {
        // safe: false makes a value that does not fit an error, not a null.
        let options = arrow::compute::CastOptions {
            safe: false,
            ..Default::default()
        };
        let mut columns = Vec::with_capacity(self.source.len());
        for (field, &i) in self.target.fields().iter().zip(&self.source) {
            let column = batch.column(i);
            if !field.is_nullable() && column.null_count() > 0 {
                return Err(format!(
                    "Column {:?} is required but has nulls",
                    field.name()
                ));
            }
            let column = if column.data_type() == field.data_type() {
                Arc::clone(column)
            } else {
                arrow::compute::cast_with_options(column, field.data_type(), &options)
                    .map_err(|e| format!("Column {:?}: {e}", field.name()))?
            };
            columns.push(column);
        }
        RecordBatch::try_new(self.target.clone(), columns).map_err(|e| e.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use arrow_array::{
        Array, ArrayRef, Int16Array, Int32Array, Int64Array, LargeStringArray, StringArray,
    };
    use arrow_schema::Field;

    fn table() -> SchemaRef {
        Arc::new(Schema::new(vec![
            Field::new("id", DataType::Int64, false),
            Field::new("name", DataType::Utf8, true),
        ]))
    }

    #[test]
    fn the_diff_has_the_rest_api_shape() {
        let incoming = Schema::new(vec![
            Field::new("id", DataType::Int32, false),
            Field::new("extra", DataType::Utf8, true),
        ]);
        let d = Conformer::new("a.b.t", table(), &incoming).unwrap_err();
        let json = serde_json::to_value(&d).unwrap();
        assert_eq!(json["new_columns"], serde_json::json!(["extra"]));
        assert_eq!(json["missing_columns"], serde_json::json!(["name"]));
        assert_eq!(
            json["retyped_columns"],
            serde_json::json!(["id (long -> int)"])
        );
        assert!(json["message"].as_str().unwrap().contains("a.b.t"));
    }

    #[test]
    fn column_order_and_string_width_do_not_matter() {
        let incoming = Schema::new(vec![
            Field::new("name", DataType::LargeUtf8, true),
            Field::new("id", DataType::Int64, true),
        ]);
        let c = Conformer::new("a.b.t", table(), &incoming).unwrap();
        let columns: Vec<ArrayRef> = vec![
            Arc::new(LargeStringArray::from(vec![Some("x"), None])),
            Arc::new(Int64Array::from(vec![1, 2])),
        ];
        let out = c
            .conform(&RecordBatch::try_new(Arc::new(incoming), columns).unwrap())
            .unwrap();
        assert_eq!(out.schema(), table());
        let names = out
            .column(1)
            .as_any()
            .downcast_ref::<StringArray>()
            .unwrap();
        assert!(names.value(0) == "x" && names.is_null(1));
    }

    #[test]
    fn nulls_in_a_required_column_are_refused() {
        let incoming = Schema::new(vec![
            Field::new("id", DataType::Int64, true),
            Field::new("name", DataType::Utf8, true),
        ]);
        let c = Conformer::new("a.b.t", table(), &incoming).unwrap();
        let columns: Vec<ArrayRef> = vec![
            Arc::new(Int64Array::from(vec![Some(1), None])),
            Arc::new(StringArray::from(vec!["x", "y"])),
        ];
        let e = c
            .conform(&RecordBatch::try_new(Arc::new(incoming), columns).unwrap())
            .unwrap_err();
        assert!(e.contains("\"id\" is required"), "{e}");
    }

    #[test]
    fn only_lossless_types_match() {
        let us = TimeUnit::Microsecond;
        let fits = |table: DataType, sent: DataType| {
            drift(
                "t",
                &Schema::new(vec![Field::new("c", table, true)]),
                &Schema::new(vec![Field::new("c", sent, true)]),
            )
            .is_none()
        };
        assert!(fits(DataType::Int32, DataType::Int16));
        assert!(fits(
            DataType::Timestamp(us, None),
            DataType::Timestamp(TimeUnit::Millisecond, None)
        ));
        assert!(fits(
            DataType::Timestamp(us, Some("+00:00".into())),
            DataType::Timestamp(us, Some("UTC".into()))
        ));
        assert!(!fits(
            DataType::Timestamp(us, None),
            DataType::Timestamp(TimeUnit::Nanosecond, None)
        ));
        assert!(!fits(
            DataType::Timestamp(us, None),
            DataType::Timestamp(us, Some("UTC".into()))
        ));
        assert!(!fits(DataType::Int32, DataType::UInt32));
        assert!(!fits(
            DataType::Decimal128(10, 2),
            DataType::Decimal128(12, 2)
        ));
        assert!(!fits(DataType::Utf8, DataType::Utf8View));
        let dictionary = DataType::Dictionary(Box::new(DataType::Int32), Box::new(DataType::Utf8));
        assert!(!fits(DataType::Utf8, dictionary));
    }

    #[test]
    fn small_integers_are_widened() {
        let t = Arc::new(Schema::new(vec![Field::new("n", DataType::Int32, true)]));
        let sent = Arc::new(Schema::new(vec![Field::new("n", DataType::Int16, true)]));
        let batch =
            RecordBatch::try_new(sent.clone(), vec![Arc::new(Int16Array::from(vec![7]))]).unwrap();
        let out = Conformer::new("t", t, &sent)
            .unwrap()
            .conform(&batch)
            .unwrap();
        assert_eq!(
            out.column(0)
                .as_any()
                .downcast_ref::<Int32Array>()
                .unwrap()
                .value(0),
            7
        );
    }

    #[test]
    fn a_repeated_column_is_refused() {
        let f = || Field::new("id", DataType::Int64, false);
        assert!(Conformer::new("t", table(), &Schema::new(vec![f(), f()])).is_err());
    }
}
