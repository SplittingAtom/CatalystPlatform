#!/usr/bin/env python3
"""
Catalog Operations Profiler

Profiles the Catalyst catalog to identify performance bottlenecks.
Measures timing for various operations and identifies I/O vs CPU bound work.
"""

import asyncio
import cProfile
import io
import pstats
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import wraps
from typing import Any, Callable

# Add project root to path
sys.path.insert(0, "/home/ansible/projects/catalyst")

# Load environment variables
import os
env_file = "/home/ansible/projects/catalyst/.env"
if os.path.exists(env_file):
    with open(env_file) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                os.environ.setdefault(key.strip(), value.strip())

import psutil
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn

console = Console()


@dataclass
class TimingResult:
    """Result of a timing measurement."""
    operation: str
    times_ms: list[float] = field(default_factory=list)
    cpu_percent: float = 0.0
    memory_mb: float = 0.0

    @property
    def count(self) -> int:
        return len(self.times_ms)

    @property
    def mean_ms(self) -> float:
        return statistics.mean(self.times_ms) if self.times_ms else 0

    @property
    def median_ms(self) -> float:
        return statistics.median(self.times_ms) if self.times_ms else 0

    @property
    def min_ms(self) -> float:
        return min(self.times_ms) if self.times_ms else 0

    @property
    def max_ms(self) -> float:
        return max(self.times_ms) if self.times_ms else 0

    @property
    def std_ms(self) -> float:
        return statistics.stdev(self.times_ms) if len(self.times_ms) > 1 else 0

    @property
    def is_io_bound(self) -> bool:
        """Heuristic: if CPU usage is low relative to wall time, it's I/O bound."""
        return self.cpu_percent < 30


@contextmanager
def timed_operation():
    """Context manager to time an operation."""
    process = psutil.Process()
    cpu_start = process.cpu_times()
    mem_start = process.memory_info().rss
    start = time.perf_counter()

    result = {"elapsed_ms": 0, "cpu_percent": 0, "memory_mb": 0}
    try:
        yield result
    finally:
        elapsed = time.perf_counter() - start
        cpu_end = process.cpu_times()
        mem_end = process.memory_info().rss

        cpu_time = (cpu_end.user - cpu_start.user) + (cpu_end.system - cpu_start.system)
        result["elapsed_ms"] = elapsed * 1000
        result["cpu_percent"] = (cpu_time / elapsed * 100) if elapsed > 0 else 0
        result["memory_mb"] = (mem_end - mem_start) / (1024 * 1024)


def profile_operation(func: Callable, *args, iterations: int = 5, **kwargs) -> TimingResult:
    """Profile an operation multiple times."""
    result = TimingResult(operation=func.__name__)

    for _ in range(iterations):
        with timed_operation() as timing:
            func(*args, **kwargs)
        result.times_ms.append(timing["elapsed_ms"])
        result.cpu_percent = max(result.cpu_percent, timing["cpu_percent"])
        result.memory_mb = max(result.memory_mb, timing["memory_mb"])

    return result


class CatalogProfiler:
    """Profiles catalog operations."""

    def __init__(self):
        self.results: list[TimingResult] = []
        self.catalog = None
        self.query_engine = None

    def setup(self):
        """Initialize catalog and query engine."""
        console.print("[bold blue]Initializing catalog...[/]")

        from core.catalog import Catalog
        from core import query as query_module

        with timed_operation() as timing:
            self.catalog = Catalog()
            # Force catalog connection
            _ = self.catalog.catalog

        self.results.append(TimingResult(
            operation="catalog_init",
            times_ms=[timing["elapsed_ms"]],
            cpu_percent=timing["cpu_percent"],
            memory_mb=timing["memory_mb"]
        ))
        console.print(f"  Catalog initialized in {timing['elapsed_ms']:.1f}ms")

        self.query_module = query_module
        console.print(f"  Query module loaded")

    def profile_list_namespaces(self, iterations: int = 10):
        """Profile listing namespaces."""
        console.print("[bold]Profiling list_namespaces...[/]")

        result = profile_operation(
            self.catalog.list_namespaces,
            iterations=iterations
        )
        result.operation = "list_namespaces"
        self.results.append(result)
        console.print(f"  Mean: {result.mean_ms:.2f}ms, Std: {result.std_ms:.2f}ms")

    def profile_list_tables(self, iterations: int = 10):
        """Profile listing all tables."""
        console.print("[bold]Profiling list_all_tables...[/]")

        result = profile_operation(
            self.catalog.list_all_tables,
            iterations=iterations
        )
        result.operation = "list_all_tables"
        self.results.append(result)
        console.print(f"  Mean: {result.mean_ms:.2f}ms, Std: {result.std_ms:.2f}ms")

    def profile_get_catalog_tree(self, iterations: int = 5):
        """Profile getting full catalog tree."""
        console.print("[bold]Profiling get_catalog_tree...[/]")

        result = profile_operation(
            self.catalog.get_catalog_tree,
            iterations=iterations
        )
        result.operation = "get_catalog_tree"
        self.results.append(result)
        console.print(f"  Mean: {result.mean_ms:.2f}ms, Std: {result.std_ms:.2f}ms")

    def profile_table_load(self, table_id: str, iterations: int = 10):
        """Profile loading a specific table."""
        console.print(f"[bold]Profiling get_table({table_id})...[/]")

        result = profile_operation(
            self.catalog.get_table,
            table_id,
            iterations=iterations
        )
        result.operation = f"get_table({table_id})"
        self.results.append(result)
        console.print(f"  Mean: {result.mean_ms:.2f}ms, Std: {result.std_ms:.2f}ms")

    def profile_table_metadata(self, table_id: str, iterations: int = 10):
        """Profile getting table metadata."""
        console.print(f"[bold]Profiling get_table_metadata({table_id})...[/]")

        result = profile_operation(
            self.catalog.get_table_metadata,
            table_id,
            iterations=iterations
        )
        result.operation = f"get_table_metadata({table_id})"
        self.results.append(result)
        console.print(f"  Mean: {result.mean_ms:.2f}ms, Std: {result.std_ms:.2f}ms")

    def profile_table_schema(self, table_id: str, iterations: int = 10):
        """Profile getting table schema."""
        console.print(f"[bold]Profiling get_table_schema({table_id})...[/]")

        result = profile_operation(
            self.catalog.get_table_schema,
            table_id,
            iterations=iterations
        )
        result.operation = f"get_table_schema({table_id})"
        self.results.append(result)
        console.print(f"  Mean: {result.mean_ms:.2f}ms, Std: {result.std_ms:.2f}ms")

    def profile_table_snapshots(self, table_id: str, iterations: int = 10):
        """Profile getting table snapshots."""
        console.print(f"[bold]Profiling get_table_snapshots({table_id})...[/]")

        result = profile_operation(
            self.catalog.get_table_snapshots,
            table_id,
            iterations=iterations
        )
        result.operation = f"get_table_snapshots({table_id})"
        self.results.append(result)
        console.print(f"  Mean: {result.mean_ms:.2f}ms, Std: {result.std_ms:.2f}ms")

    def profile_table_exists(self, table_id: str, iterations: int = 20):
        """Profile checking table existence."""
        console.print(f"[bold]Profiling table_exists({table_id})...[/]")

        result = profile_operation(
            self.catalog.table_exists,
            table_id,
            iterations=iterations
        )
        result.operation = f"table_exists({table_id})"
        self.results.append(result)
        console.print(f"  Mean: {result.mean_ms:.2f}ms, Std: {result.std_ms:.2f}ms")

    def profile_sql_query(self, sql: str, iterations: int = 5):
        """Profile SQL query execution."""
        console.print(f"[bold]Profiling SQL query...[/]")

        def run_query():
            return self.query_module.query_sql(self.catalog, sql)

        result = profile_operation(run_query, iterations=iterations)
        result.operation = f"query_sql({sql[:40]}...)"
        self.results.append(result)
        console.print(f"  Mean: {result.mean_ms:.2f}ms, Std: {result.std_ms:.2f}ms")

    def profile_concurrent_table_loads(self, table_ids: list[str], iterations: int = 3):
        """Profile concurrent table loading."""
        console.print(f"[bold]Profiling concurrent table loads ({len(table_ids)} tables)...[/]")

        def load_all_sequential():
            for tid in table_ids:
                self.catalog.get_table(tid)

        def load_all_parallel():
            with ThreadPoolExecutor(max_workers=4) as executor:
                list(executor.map(self.catalog.get_table, table_ids))

        seq_result = profile_operation(load_all_sequential, iterations=iterations)
        seq_result.operation = f"sequential_load({len(table_ids)} tables)"
        self.results.append(seq_result)
        console.print(f"  Sequential Mean: {seq_result.mean_ms:.2f}ms")

        par_result = profile_operation(load_all_parallel, iterations=iterations)
        par_result.operation = f"parallel_load({len(table_ids)} tables)"
        self.results.append(par_result)
        console.print(f"  Parallel Mean: {par_result.mean_ms:.2f}ms")

        speedup = seq_result.mean_ms / par_result.mean_ms if par_result.mean_ms > 0 else 0
        console.print(f"  Speedup: {speedup:.2f}x")

    def profile_pyiceberg_internal(self, table_id: str):
        """Profile PyIceberg internal operations."""
        console.print(f"[bold]Profiling PyIceberg internals for {table_id}...[/]")

        # Profile the cProfile output
        profiler = cProfile.Profile()
        profiler.enable()

        for _ in range(5):
            self.catalog.get_table(table_id)

        profiler.disable()

        # Get stats
        stream = io.StringIO()
        stats = pstats.Stats(profiler, stream=stream)
        stats.sort_stats('cumulative')
        stats.print_stats(20)

        console.print("[dim]Top 20 functions by cumulative time:[/]")
        console.print(stream.getvalue())

    def profile_postgresql_operations(self):
        """Profile direct PostgreSQL operations to measure DB latency."""
        console.print("[bold]Profiling PostgreSQL operations...[/]")

        import psycopg2
        from config.settings import get_settings

        settings = get_settings()

        # Connect to catalog DB
        conn = psycopg2.connect(
            host=settings.catalog.pg_host,
            port=settings.catalog.pg_port,
            database=settings.catalog.pg_database,
            user=settings.catalog.pg_user,
            password=settings.catalog.pg_password
        )

        cursor = conn.cursor()

        # Profile simple query
        times = []
        for _ in range(20):
            with timed_operation() as timing:
                cursor.execute("SELECT 1")
                cursor.fetchone()
            times.append(timing["elapsed_ms"])

        result = TimingResult(operation="pg_simple_query", times_ms=times)
        self.results.append(result)
        console.print(f"  Simple query: Mean {result.mean_ms:.3f}ms, Std {result.std_ms:.3f}ms")

        # Profile namespace listing query
        times = []
        for _ in range(10):
            with timed_operation() as timing:
                cursor.execute("""
                    SELECT DISTINCT catalog_name, namespace
                    FROM iceberg_namespace_properties
                """)
                cursor.fetchall()
            times.append(timing["elapsed_ms"])

        result = TimingResult(operation="pg_list_namespaces", times_ms=times)
        self.results.append(result)
        console.print(f"  List namespaces: Mean {result.mean_ms:.3f}ms, Std {result.std_ms:.3f}ms")

        # Profile table listing query
        times = []
        for _ in range(10):
            with timed_operation() as timing:
                cursor.execute("""
                    SELECT catalog_name, table_namespace, table_name
                    FROM iceberg_tables
                """)
                cursor.fetchall()
            times.append(timing["elapsed_ms"])

        result = TimingResult(operation="pg_list_tables", times_ms=times)
        self.results.append(result)
        console.print(f"  List tables: Mean {result.mean_ms:.3f}ms, Std {result.std_ms:.3f}ms")

        # Profile metadata fetch
        times = []
        for _ in range(10):
            with timed_operation() as timing:
                cursor.execute("""
                    SELECT metadata_location, previous_metadata_location
                    FROM iceberg_tables
                    LIMIT 1
                """)
                cursor.fetchone()
            times.append(timing["elapsed_ms"])

        result = TimingResult(operation="pg_get_metadata_loc", times_ms=times)
        self.results.append(result)
        console.print(f"  Get metadata location: Mean {result.mean_ms:.3f}ms, Std {result.std_ms:.3f}ms")

        cursor.close()
        conn.close()

    def print_summary(self):
        """Print profiling summary."""
        console.print("\n")
        console.print(Panel.fit("[bold blue]Catalog Profiling Summary[/]"))

        table = Table(show_header=True, header_style="bold magenta")
        table.add_column("Operation", style="cyan")
        table.add_column("Count", justify="right")
        table.add_column("Mean (ms)", justify="right")
        table.add_column("Median (ms)", justify="right")
        table.add_column("Min (ms)", justify="right")
        table.add_column("Max (ms)", justify="right")
        table.add_column("Std (ms)", justify="right")
        table.add_column("CPU %", justify="right")
        table.add_column("Type", style="yellow")

        for r in self.results:
            bound_type = "[green]I/O[/]" if r.is_io_bound else "[red]CPU[/]"
            table.add_row(
                r.operation[:50],
                str(r.count),
                f"{r.mean_ms:.2f}",
                f"{r.median_ms:.2f}",
                f"{r.min_ms:.2f}",
                f"{r.max_ms:.2f}",
                f"{r.std_ms:.2f}",
                f"{r.cpu_percent:.1f}",
                bound_type
            )

        console.print(table)

        # Analysis
        console.print("\n[bold]Analysis:[/]")

        io_bound = [r for r in self.results if r.is_io_bound]
        cpu_bound = [r for r in self.results if not r.is_io_bound]

        console.print(f"  I/O bound operations: {len(io_bound)}")
        console.print(f"  CPU bound operations: {len(cpu_bound)}")

        if io_bound:
            slowest_io = max(io_bound, key=lambda r: r.mean_ms)
            console.print(f"\n  [yellow]Slowest I/O operation:[/] {slowest_io.operation} ({slowest_io.mean_ms:.2f}ms)")

        if cpu_bound:
            slowest_cpu = max(cpu_bound, key=lambda r: r.mean_ms)
            console.print(f"  [yellow]Slowest CPU operation:[/] {slowest_cpu.operation} ({slowest_cpu.mean_ms:.2f}ms)")

        # Calculate overhead
        pg_ops = [r for r in self.results if r.operation.startswith("pg_")]
        catalog_ops = [r for r in self.results if not r.operation.startswith("pg_") and "init" not in r.operation]

        if pg_ops and catalog_ops:
            pg_avg = statistics.mean([r.mean_ms for r in pg_ops])
            cat_avg = statistics.mean([r.mean_ms for r in catalog_ops])
            overhead = cat_avg - pg_avg
            console.print(f"\n  [cyan]Average PostgreSQL latency:[/] {pg_avg:.2f}ms")
            console.print(f"  [cyan]Average catalog operation:[/] {cat_avg:.2f}ms")
            console.print(f"  [cyan]Python/PyIceberg overhead:[/] ~{overhead:.2f}ms ({overhead/cat_avg*100:.1f}%)")


def main():
    console.print(Panel.fit("[bold green]Catalyst Catalog Profiler[/]"))
    console.print()

    profiler = CatalogProfiler()

    # Initialize
    profiler.setup()
    console.print()

    # Profile PostgreSQL directly
    profiler.profile_postgresql_operations()
    console.print()

    # Get list of tables for testing
    tables = profiler.catalog.list_all_tables()
    console.print(f"[bold]Found {len(tables)} tables in catalog[/]")
    console.print()

    # Profile namespace operations
    profiler.profile_list_namespaces()

    # Profile table listing
    profiler.profile_list_tables()

    # Profile catalog tree
    profiler.profile_get_catalog_tree()
    console.print()

    # Profile individual table operations if tables exist
    if tables:
        # Pick a table for detailed profiling
        test_table = tables[0]
        console.print(f"[bold]Using table '{test_table}' for detailed profiling[/]")
        console.print()

        profiler.profile_table_exists(test_table)
        profiler.profile_table_load(test_table)
        profiler.profile_table_schema(test_table)
        profiler.profile_table_metadata(test_table)
        profiler.profile_table_snapshots(test_table)
        console.print()

        # Profile concurrent access
        if len(tables) >= 4:
            profiler.profile_concurrent_table_loads(tables[:4])
        console.print()

        # Profile SQL query
        profiler.profile_sql_query(f"SELECT * FROM {test_table} LIMIT 100")
        console.print()

        # Profile PyIceberg internals
        profiler.profile_pyiceberg_internal(test_table)
    else:
        console.print("[yellow]No tables found - skipping table-specific profiling[/]")

    # Print summary
    profiler.print_summary()

    # Recommendations
    console.print("\n[bold]Recommendations:[/]")

    io_heavy = any(r.is_io_bound and r.mean_ms > 50 for r in profiler.results)
    cpu_heavy = any(not r.is_io_bound and r.mean_ms > 50 for r in profiler.results)

    if io_heavy:
        console.print("  • [yellow]I/O bound bottlenecks detected[/] - Rust rewrite unlikely to help")
        console.print("    Consider: Connection pooling, caching, async I/O improvements")

    if cpu_heavy:
        console.print("  • [red]CPU bound bottlenecks detected[/] - Rust rewrite could help")
        console.print("    Consider: PyO3 bindings for hot paths, algorithm optimization")

    if not io_heavy and not cpu_heavy:
        console.print("  • [green]No significant bottlenecks detected[/]")
        console.print("    Current performance is acceptable for most use cases")


if __name__ == "__main__":
    main()
