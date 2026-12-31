//! Process-wide read cache for immutable Iceberg files (CAT-266).
//!
//! Every DataFusion query re-read Parquet byte ranges (and HEADed each file for
//! its size) from the single MinIO box, which capped throughput at MinIO's
//! request rate no matter how many flight-rust replicas ran. Iceberg never
//! rewrites a file in place — data files, manifests, manifest lists and
//! metadata JSON all get new paths on every commit — so bytes keyed by
//! `(path, range)` are valid forever and can be served from memory.
//!
//! [`CachingStorageFactory`] wraps the opendal factory used for every table's
//! `FileIO`; its storage serves `reader()` ranges, `read()` and `metadata()`
//! through one shared, byte-bounded LRU ([`ReadCache`]). Concurrent misses for
//! the same key are coalesced into a single upstream request. flight-rust is
//! read-only (CAT-251), so writes pass straight through and are never cached.
//!
//! Sized by `FLIGHT_READ_CACHE_MB` (default 1024; `0` disables the wrapper).

use std::fmt;
use std::ops::Range;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, OnceLock, Weak};

use async_trait::async_trait;
use bytes::Bytes;
use futures::stream::BoxStream;
use iceberg::io::{
    FileMetadata, FileRead, FileWrite, InputFile, OutputFile, Storage, StorageConfig,
    StorageFactory,
};
use iceberg::{Error as IcebergError, ErrorKind, Result as IcebergResult};
use moka::future::Cache;
use serde::{Deserialize, Serialize};
use tokio::sync::OnceCell;

/// Env var for the cache budget in MiB.
pub const READ_CACHE_ENV: &str = "FLIGHT_READ_CACHE_MB";
const DEFAULT_READ_CACHE_MB: u64 = 1024;
const MAX_READ_CACHE_MB: u64 = 64 * 1024;
/// A single entry may use at most this fraction of the budget, so one huge
/// read cannot flush everything else.
const MAX_ENTRY_FRACTION: u64 = 8;
/// Key used for whole-file `read()` results.
const WHOLE_FILE: Range<u64> = 0..u64::MAX;

/// Parse the configured budget in bytes; `None` disables the cache.
pub fn configured_budget_bytes(raw: Option<&str>) -> Option<u64> {
    let mb = match raw.map(str::trim) {
        None | Some("") => DEFAULT_READ_CACHE_MB,
        Some(v) => match v.parse::<u64>() {
            Ok(n) if n <= MAX_READ_CACHE_MB => n,
            _ => {
                tracing::error!("Invalid {READ_CACHE_ENV}={v:?}; using {DEFAULT_READ_CACHE_MB}");
                DEFAULT_READ_CACHE_MB
            }
        },
    };
    (mb > 0).then_some(mb * 1024 * 1024)
}

#[derive(Clone, Debug, Hash, PartialEq, Eq)]
struct RangeKey {
    path: Arc<str>,
    start: u64,
    end: u64,
}

/// Point-in-time cache counters (exposed on `/cache/status`).
#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct ReadCacheStats {
    pub enabled: bool,
    pub budget_bytes: u64,
    pub weighted_bytes: u64,
    pub entries: u64,
    pub hits: u64,
    pub misses: u64,
    pub bypassed_oversize: u64,
}

/// Shared byte-range cache.
pub struct ReadCache {
    ranges: Cache<RangeKey, Bytes>,
    sizes: Cache<Arc<str>, u64>,
    budget: u64,
    max_entry: u64,
    hits: AtomicU64,
    misses: AtomicU64,
    bypassed: AtomicU64,
}

impl fmt::Debug for ReadCache {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("ReadCache")
            .field("budget", &self.budget)
            .finish()
    }
}

impl ReadCache {
    pub fn new(budget_bytes: u64) -> Self {
        let ranges = Cache::builder()
            .max_capacity(budget_bytes)
            .weigher(|k: &RangeKey, v: &Bytes| {
                let weight = v.len() + k.path.len() + 32;
                u32::try_from(weight).unwrap_or(u32::MAX)
            })
            .build();
        Self {
            ranges,
            sizes: Cache::builder().max_capacity(100_000).build(),
            budget: budget_bytes,
            max_entry: (budget_bytes / MAX_ENTRY_FRACTION).max(1),
            hits: AtomicU64::new(0),
            misses: AtomicU64::new(0),
            bypassed: AtomicU64::new(0),
        }
    }

    /// Serve `range` of `path` from cache, or load it once via `fetch`
    /// (concurrent callers for the same key share one fetch).
    async fn get_range<F, Fut>(
        &self,
        path: &Arc<str>,
        range: Range<u64>,
        fetch: F,
    ) -> IcebergResult<Bytes>
    where
        F: FnOnce() -> Fut,
        Fut: std::future::Future<Output = IcebergResult<Bytes>>,
    {
        let len = range.end.saturating_sub(range.start);
        if range != WHOLE_FILE && len > self.max_entry {
            self.bypassed.fetch_add(1, Ordering::Relaxed);
            return fetch().await;
        }
        let key = RangeKey {
            path: path.clone(),
            start: range.start,
            end: range.end,
        };
        if let Some(hit) = self.ranges.get(&key).await {
            self.hits.fetch_add(1, Ordering::Relaxed);
            return Ok(hit);
        }
        self.misses.fetch_add(1, Ordering::Relaxed);
        let max_entry = self.max_entry;
        self.ranges
            .try_get_with(key.clone(), async move { fetch().await })
            .await
            .map(|bytes| {
                // Whole-file reads only learn their size after the fact.
                if bytes.len() as u64 > max_entry {
                    let ranges = self.ranges.clone();
                    tokio::spawn(async move { ranges.invalidate(&key).await });
                }
                bytes
            })
            .map_err(|e: Arc<IcebergError>| {
                IcebergError::new(ErrorKind::Unexpected, format!("cached read failed: {e}"))
            })
    }

    async fn get_size<F, Fut>(&self, path: &Arc<str>, fetch: F) -> IcebergResult<u64>
    where
        F: FnOnce() -> Fut,
        Fut: std::future::Future<Output = IcebergResult<u64>>,
    {
        if let Some(size) = self.sizes.get(path).await {
            self.hits.fetch_add(1, Ordering::Relaxed);
            return Ok(size);
        }
        self.misses.fetch_add(1, Ordering::Relaxed);
        self.sizes
            .try_get_with(path.clone(), async move { fetch().await })
            .await
            .map_err(|e: Arc<IcebergError>| {
                IcebergError::new(
                    ErrorKind::Unexpected,
                    format!("cached metadata failed: {e}"),
                )
            })
    }

    pub async fn stats(&self) -> ReadCacheStats {
        self.ranges.run_pending_tasks().await;
        ReadCacheStats {
            enabled: true,
            budget_bytes: self.budget,
            weighted_bytes: self.ranges.weighted_size(),
            entries: self.ranges.entry_count(),
            hits: self.hits.load(Ordering::Relaxed),
            misses: self.misses.load(Ordering::Relaxed),
            bypassed_oversize: self.bypassed.load(Ordering::Relaxed),
        }
    }
}

static GLOBAL: OnceLock<Option<Arc<ReadCache>>> = OnceLock::new();

/// The process-wide cache, sized from the environment on first use.
pub fn global_cache() -> Option<Arc<ReadCache>> {
    GLOBAL
        .get_or_init(|| {
            let budget = configured_budget_bytes(std::env::var(READ_CACHE_ENV).ok().as_deref())?;
            tracing::info!("Iceberg read cache enabled: {} MiB", budget / (1024 * 1024));
            Some(Arc::new(ReadCache::new(budget)))
        })
        .clone()
}

/// Stats for `/cache/status`; `enabled: false` when the cache is off.
pub async fn global_stats() -> ReadCacheStats {
    match global_cache() {
        Some(cache) => cache.stats().await,
        None => ReadCacheStats {
            enabled: false,
            budget_bytes: 0,
            weighted_bytes: 0,
            entries: 0,
            hits: 0,
            misses: 0,
            bypassed_oversize: 0,
        },
    }
}

/// Wrap `inner` so every storage it builds reads through `cache`.
#[derive(Debug, Serialize, Deserialize)]
pub struct CachingStorageFactory {
    #[serde(skip, default = "unset_factory")]
    inner: Option<Arc<dyn StorageFactory>>,
    #[serde(skip)]
    cache: Option<Arc<ReadCache>>,
}

fn unset_factory() -> Option<Arc<dyn StorageFactory>> {
    None
}

impl CachingStorageFactory {
    pub fn new(inner: Arc<dyn StorageFactory>, cache: Arc<ReadCache>) -> Self {
        Self {
            inner: Some(inner),
            cache: Some(cache),
        }
    }
}

fn not_configured() -> IcebergError {
    IcebergError::new(
        ErrorKind::Unexpected,
        "caching storage used without an inner storage",
    )
}

#[typetag::serde(name = "catalyst-caching")]
impl StorageFactory for CachingStorageFactory {
    fn build(&self, config: &StorageConfig) -> IcebergResult<Arc<dyn Storage>> {
        let (Some(inner), Some(cache)) = (&self.inner, &self.cache) else {
            return Err(not_configured());
        };
        let inner_storage = inner.build(config)?;
        let storage: Arc<CachingStorage> = Arc::new_cyclic(|me| CachingStorage {
            inner: Some(inner_storage),
            cache: Some(cache.clone()),
            me: me.clone(),
        });
        Ok(storage)
    }
}

/// Storage that reads through the shared cache and writes straight through.
#[derive(Debug, Serialize, Deserialize)]
pub struct CachingStorage {
    #[serde(skip)]
    inner: Option<Arc<dyn Storage>>,
    #[serde(skip)]
    cache: Option<Arc<ReadCache>>,
    #[serde(skip)]
    me: Weak<CachingStorage>,
}

impl CachingStorage {
    fn parts(&self) -> IcebergResult<(&Arc<dyn Storage>, &Arc<ReadCache>)> {
        match (&self.inner, &self.cache) {
            (Some(i), Some(c)) => Ok((i, c)),
            _ => Err(not_configured()),
        }
    }

    fn inner(&self) -> IcebergResult<&Arc<dyn Storage>> {
        self.inner.as_ref().ok_or_else(not_configured)
    }
}

#[async_trait]
#[typetag::serde(name = "catalyst-caching")]
impl Storage for CachingStorage {
    async fn exists(&self, path: &str) -> IcebergResult<bool> {
        self.inner()?.exists(path).await
    }

    async fn metadata(&self, path: &str) -> IcebergResult<FileMetadata> {
        let (inner, cache) = self.parts()?;
        let key: Arc<str> = Arc::from(path);
        let size = cache
            .get_size(&key, || async {
                inner.metadata(path).await.map(|m| m.size)
            })
            .await?;
        Ok(FileMetadata { size })
    }

    async fn read(&self, path: &str) -> IcebergResult<Bytes> {
        let (inner, cache) = self.parts()?;
        let key: Arc<str> = Arc::from(path);
        cache.get_range(&key, WHOLE_FILE, || inner.read(path)).await
    }

    async fn reader(&self, path: &str) -> IcebergResult<Box<dyn FileRead>> {
        let (inner, cache) = self.parts()?;
        Ok(Box::new(CachingFileRead {
            path: Arc::from(path),
            storage: inner.clone(),
            cache: cache.clone(),
            upstream: OnceCell::new(),
        }))
    }

    async fn write(&self, path: &str, bs: Bytes) -> IcebergResult<()> {
        self.inner()?.write(path, bs).await
    }

    async fn writer(&self, path: &str) -> IcebergResult<Box<dyn FileWrite>> {
        self.inner()?.writer(path).await
    }

    async fn delete(&self, path: &str) -> IcebergResult<()> {
        self.inner()?.delete(path).await
    }

    async fn delete_prefix(&self, path: &str) -> IcebergResult<()> {
        self.inner()?.delete_prefix(path).await
    }

    async fn delete_stream(&self, paths: BoxStream<'static, String>) -> IcebergResult<()> {
        self.inner()?.delete_stream(paths).await
    }

    fn new_input(&self, path: &str) -> IcebergResult<InputFile> {
        // InputFile must route reads back through this (caching) storage.
        let me: Arc<dyn Storage> = self.me.upgrade().ok_or_else(not_configured)?;
        Ok(InputFile::new(me, path.to_string()))
    }

    fn new_output(&self, path: &str) -> IcebergResult<OutputFile> {
        self.inner()?.new_output(path)
    }
}

/// Range reader that only opens an upstream reader on its first miss.
struct CachingFileRead {
    path: Arc<str>,
    storage: Arc<dyn Storage>,
    cache: Arc<ReadCache>,
    upstream: OnceCell<Box<dyn FileRead>>,
}

#[async_trait]
impl FileRead for CachingFileRead {
    async fn read(&self, range: Range<u64>) -> IcebergResult<Bytes> {
        let fetch_range = range.clone();
        self.cache
            .get_range(&self.path, range, || async move {
                let reader = self
                    .upstream
                    .get_or_try_init(|| self.storage.reader(&self.path))
                    .await?;
                reader.read(fetch_range).await
            })
            .await
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use iceberg::io::{FileIOBuilder, MemoryStorageFactory};
    use std::sync::atomic::AtomicUsize;

    #[test]
    fn budget_parsing() {
        assert_eq!(configured_budget_bytes(None), Some(1024 * 1024 * 1024));
        assert_eq!(configured_budget_bytes(Some("0")), None);
        assert_eq!(
            configured_budget_bytes(Some("256")),
            Some(256 * 1024 * 1024)
        );
        assert_eq!(
            configured_budget_bytes(Some("junk")),
            Some(1024 * 1024 * 1024)
        );
        assert_eq!(
            configured_budget_bytes(Some("99999999")),
            Some(1024 * 1024 * 1024)
        );
    }

    fn counting_fetch(
        counter: &Arc<AtomicUsize>,
        data: &'static [u8],
    ) -> impl std::future::Future<Output = IcebergResult<Bytes>> {
        let counter = counter.clone();
        async move {
            counter.fetch_add(1, Ordering::SeqCst);
            Ok(Bytes::from_static(data))
        }
    }

    #[tokio::test]
    async fn hit_after_miss_and_distinct_ranges_do_not_alias() {
        let cache = ReadCache::new(1 << 20);
        let path: Arc<str> = Arc::from("s3://b/t/data/f.parquet");
        let calls = Arc::new(AtomicUsize::new(0));
        let a = cache
            .get_range(&path, 0..4, || counting_fetch(&calls, b"AAAA"))
            .await
            .unwrap();
        let a2 = cache
            .get_range(&path, 0..4, || counting_fetch(&calls, b"XXXX"))
            .await
            .unwrap();
        let b = cache
            .get_range(&path, 4..8, || counting_fetch(&calls, b"BBBB"))
            .await
            .unwrap();
        assert_eq!(
            (&a[..], &a2[..], &b[..]),
            (&b"AAAA"[..], &b"AAAA"[..], &b"BBBB"[..])
        );
        assert_eq!(
            calls.load(Ordering::SeqCst),
            2,
            "second read of 0..4 must be a hit"
        );
        let stats = cache.stats().await;
        assert_eq!((stats.hits, stats.misses), (1, 2));
    }

    #[tokio::test]
    async fn concurrent_misses_share_one_fetch() {
        let cache = Arc::new(ReadCache::new(1 << 20));
        let path: Arc<str> = Arc::from("s3://b/t/data/g.parquet");
        let calls = Arc::new(AtomicUsize::new(0));
        let mut tasks = Vec::new();
        for _ in 0..16 {
            let (cache, path, calls) = (cache.clone(), path.clone(), calls.clone());
            tasks.push(tokio::spawn(async move {
                cache
                    .get_range(&path, 0..3, || async {
                        calls.fetch_add(1, Ordering::SeqCst);
                        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
                        Ok(Bytes::from_static(b"xyz"))
                    })
                    .await
                    .unwrap()
            }));
        }
        for t in tasks {
            assert_eq!(&t.await.unwrap()[..], b"xyz");
        }
        assert_eq!(calls.load(Ordering::SeqCst), 1);
    }

    #[tokio::test]
    async fn oversize_ranges_bypass_and_budget_is_respected() {
        let cache = ReadCache::new(64 * 1024); // max entry = 8 KiB
        let path: Arc<str> = Arc::from("s3://b/t/data/h.parquet");
        let calls = Arc::new(AtomicUsize::new(0));
        static BIG: [u8; 16 * 1024] = [7u8; 16 * 1024];
        for _ in 0..2 {
            cache
                .get_range(&path, 0..BIG.len() as u64, || counting_fetch(&calls, &BIG))
                .await
                .unwrap();
        }
        assert_eq!(
            calls.load(Ordering::SeqCst),
            2,
            "oversize reads are never cached"
        );
        static CHUNK: [u8; 4 * 1024] = [1u8; 4 * 1024];
        for i in 0..64u64 {
            let start = i * 4096;
            cache
                .get_range(&path, start..start + 4096, || {
                    counting_fetch(&calls, &CHUNK)
                })
                .await
                .unwrap();
        }
        let stats = cache.stats().await;
        assert!(
            stats.weighted_bytes <= 64 * 1024,
            "weighted {} over budget",
            stats.weighted_bytes
        );
        assert_eq!(stats.bypassed_oversize, 2);
    }

    #[tokio::test]
    async fn errors_are_not_cached() {
        let cache = ReadCache::new(1 << 20);
        let path: Arc<str> = Arc::from("s3://b/t/data/e.parquet");
        let failed = cache
            .get_range(&path, 0..2, || async {
                Err(IcebergError::new(ErrorKind::Unexpected, "boom"))
            })
            .await;
        assert!(failed.is_err());
        let ok = cache
            .get_range(&path, 0..2, || async { Ok(Bytes::from_static(b"ok")) })
            .await
            .unwrap();
        assert_eq!(&ok[..], b"ok");
    }

    /// End to end through FileIO: reads go through the cache, the second
    /// InputFile read of the same file is a hit, writes pass through.
    #[tokio::test]
    async fn file_io_reads_through_cache_and_writes_pass_through() {
        let cache = Arc::new(ReadCache::new(1 << 20));
        let factory = Arc::new(CachingStorageFactory::new(
            Arc::new(MemoryStorageFactory),
            cache.clone(),
        ));
        let io = FileIOBuilder::new(factory).build();
        let path = "memory://warehouse/t/data/x.parquet";
        io.new_output(path)
            .unwrap()
            .write(Bytes::from_static(b"0123456789"))
            .await
            .unwrap();

        let input = io.new_input(path).unwrap();
        assert_eq!(input.metadata().await.unwrap().size, 10);
        let reader = input.reader().await.unwrap();
        assert_eq!(&reader.read(2..5).await.unwrap()[..], b"234");
        let again = io.new_input(path).unwrap().reader().await.unwrap();
        assert_eq!(&again.read(2..5).await.unwrap()[..], b"234");
        assert_eq!(
            &io.new_input(path).unwrap().read().await.unwrap()[..],
            b"0123456789"
        );

        let stats = cache.stats().await;
        assert!(stats.hits >= 1, "expected a range hit, got {stats:?}");
        assert_eq!(stats.misses, 3, "size + range + whole file: {stats:?}");
    }
}
