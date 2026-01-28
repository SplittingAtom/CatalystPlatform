"""Secure Python function executor with sandboxing.

This module provides secure execution of user-defined Python functions
with AST validation, import whitelisting, and subprocess isolation.
"""

import ast
import json
import logging
import os
import subprocess
import tempfile
import time
from typing import Any

logger = logging.getLogger(__name__)

# Whitelisted imports - safe modules for data processing
ALLOWED_IMPORTS = {
    # Data processing
    "polars",
    "pandas",
    "numpy",
    # Math and utilities
    "math",
    "datetime",
    "json",
    "re",
    "collections",
    "itertools",
    "functools",
    "typing",
    # Statistics
    "statistics",
    # String utilities
    "string",
    "textwrap",
    # Data structures
    "dataclasses",
    "enum",
    "decimal",
    "fractions",
    # Date/Time
    "time",
    "calendar",
    # UUID
    "uuid",
}

# Blocked function names and attributes
BLOCKED_NAMES = {
    # Code execution
    "exec",
    "eval",
    "compile",
    "__import__",
    # File system access
    "open",
    "input",
    # Introspection that could be dangerous
    "globals",
    "locals",
    "vars",
    "dir",
    "getattr",
    "setattr",
    "delattr",
    "hasattr",
    # System access
    "breakpoint",
    "exit",
    "quit",
    # Process control
    "os",
    "sys",
    "subprocess",
    "shutil",
    "pathlib",
    # Network access (block raw network imports)
    "socket",
    "http",
    "urllib",
    "requests",
    "httpx",
    "aiohttp",
    # Object introspection that could bypass sandboxing
    "type",
    "object",
    "__builtins__",
}

# Blocked module-level attributes
BLOCKED_ATTRIBUTES = {
    "os.system",
    "os.popen",
    "os.spawn",
    "os.exec",
    "os.fork",
    "subprocess.run",
    "subprocess.call",
    "subprocess.Popen",
}


class FunctionValidationError(Exception):
    """Raised when function code validation fails."""

    pass


class FunctionExecutionError(Exception):
    """Raised when function execution fails."""

    pass


def validate_function_code(code: str) -> tuple[bool, str, list[str]]:
    """Validate function code using AST analysis.

    Args:
        code: Python source code to validate

    Returns:
        Tuple of (is_valid, error_message, warnings)
    """
    warnings: list[str] = []

    # Check for syntax errors
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return False, f"Syntax error on line {e.lineno}: {e.msg}", []

    # Validate AST nodes
    for node in ast.walk(tree):
        # Check imports
        if isinstance(node, ast.Import):
            for alias in node.names:
                module = alias.name.split(".")[0]
                if module not in ALLOWED_IMPORTS:
                    return False, f"Import not allowed: {alias.name}", []

        elif isinstance(node, ast.ImportFrom):
            if node.module:
                module = node.module.split(".")[0]
                if module not in ALLOWED_IMPORTS:
                    return False, f"Import not allowed: {node.module}", []

        # Check for blocked function calls by name
        elif isinstance(node, ast.Name):
            if node.id in BLOCKED_NAMES:
                return False, f"Blocked identifier: {node.id}", []

        # Check for blocked attribute access
        elif isinstance(node, ast.Attribute):
            # Block dunder attributes (potential sandbox escape)
            if node.attr.startswith("__") and node.attr.endswith("__"):
                return False, f"Dunder attribute access not allowed: {node.attr}", []

            # Build the full attribute path
            attr_path = _get_attribute_path(node)
            if attr_path:
                # Check if any blocked attribute is a prefix
                for blocked in BLOCKED_ATTRIBUTES:
                    if attr_path.startswith(blocked):
                        return False, f"Blocked attribute access: {attr_path}", []

        # Check for dangerous function calls
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id in BLOCKED_NAMES:
                    return False, f"Blocked function call: {node.func.id}", []

    # Check for a function definition
    has_function = any(isinstance(node, ast.FunctionDef) for node in ast.walk(tree))
    if not has_function:
        return False, "Code must contain at least one function definition", []

    # Warn about potentially slow operations
    for node in ast.walk(tree):
        if isinstance(node, ast.While):
            warnings.append("While loops may cause timeouts - consider using vectorized operations")
        if isinstance(node, ast.For):
            # Nested for loops
            for child in ast.walk(node):
                if isinstance(child, ast.For) and child != node:
                    warnings.append(
                        "Nested for loops may be slow - consider using vectorized operations"
                    )

    return True, "", warnings


def _get_attribute_path(node: ast.Attribute) -> str:
    """Build the full attribute path from an AST Attribute node."""
    parts = []
    current = node

    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value

    if isinstance(current, ast.Name):
        parts.append(current.id)
        return ".".join(reversed(parts))

    return ""


def extract_function_name(code: str) -> str | None:
    """Extract the first function name from code.

    Args:
        code: Python source code

    Returns:
        Function name or None if not found
    """
    try:
        tree = ast.parse(code)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                return node.name
        return None
    except SyntaxError:
        return None


def _get_type_annotation_string(annotation: ast.expr | None) -> str:
    """Convert an AST type annotation to a string representation."""
    if annotation is None:
        return "any"

    if isinstance(annotation, ast.Name):
        return annotation.id.lower()
    elif isinstance(annotation, ast.Constant):
        # Handle string annotations like 'int'
        return str(annotation.value).lower()
    elif isinstance(annotation, ast.Subscript):
        # Handle generic types like list[int], dict[str, int]
        if isinstance(annotation.value, ast.Name):
            return annotation.value.id.lower()
        return "any"
    elif isinstance(annotation, ast.Attribute):
        # Handle qualified names like typing.List
        return annotation.attr.lower()

    return "any"


def _get_default_value(default: ast.expr | None) -> tuple[bool, Any]:
    """Extract default value from AST node.

    Returns:
        Tuple of (has_default, default_value)
    """
    if default is None:
        return False, None

    if isinstance(default, ast.Constant):
        return True, default.value
    elif isinstance(default, ast.List):
        # Empty list
        if len(default.elts) == 0:
            return True, []
        # Try to evaluate simple constant lists
        try:
            values = []
            for elt in default.elts:
                if isinstance(elt, ast.Constant):
                    values.append(elt.value)
                else:
                    return True, []  # Complex list, return empty
            return True, values
        except Exception:
            return True, []
    elif isinstance(default, ast.Dict):
        # Empty dict or simple constant dict
        if len(default.keys) == 0:
            return True, {}
        return True, {}  # Complex dict, return empty
    elif isinstance(default, ast.Name):
        # Handle True, False, None
        if default.id == "True":
            return True, True
        elif default.id == "False":
            return True, False
        elif default.id == "None":
            return True, None
        return True, None  # Unknown name, default to None

    return True, None  # Has default but couldn't parse


def parse_function_signature(code: str) -> dict[str, Any]:
    """Parse function code to extract function name and parameters.

    Args:
        code: Python source code containing a function definition

    Returns:
        Dictionary with:
        - function_name: str | None
        - parameters: list of parameter dicts with name, type, required, default
        - docstring: str | None
        - valid: bool
        - error: str | None
    """
    result = {
        "function_name": None,
        "parameters": [],
        "docstring": None,
        "valid": False,
        "error": None,
    }

    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        result["error"] = f"Syntax error on line {e.lineno}: {e.msg}"
        return result

    # Find the first function definition
    func_def = None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            func_def = node
            break

    if func_def is None:
        result["error"] = "No function definition found"
        return result

    result["function_name"] = func_def.name
    result["valid"] = True

    # Extract docstring
    if (
        func_def.body
        and isinstance(func_def.body[0], ast.Expr)
        and isinstance(func_def.body[0].value, ast.Constant)
        and isinstance(func_def.body[0].value.value, str)
    ):
        result["docstring"] = func_def.body[0].value.value

    # Extract parameters
    args = func_def.args

    # Calculate defaults offset (defaults are right-aligned with args)
    num_args = len(args.args)
    num_defaults = len(args.defaults)
    defaults_offset = num_args - num_defaults

    for i, arg in enumerate(args.args):
        param_name = arg.arg
        param_type = _get_type_annotation_string(arg.annotation)

        # Check if this arg has a default value
        default_idx = i - defaults_offset
        if default_idx >= 0:
            has_default, default_value = _get_default_value(args.defaults[default_idx])
            required = False
        else:
            has_default = False
            default_value = None
            required = True

        param = {
            "name": param_name,
            "type": param_type,
            "required": required,
            "default": default_value if has_default else None,
        }
        result["parameters"].append(param)

    # Handle keyword-only args (after *)
    for i, arg in enumerate(args.kwonlyargs):
        param_name = arg.arg
        param_type = _get_type_annotation_string(arg.annotation)

        # Keyword-only args have their own defaults list
        if i < len(args.kw_defaults) and args.kw_defaults[i] is not None:
            has_default, default_value = _get_default_value(args.kw_defaults[i])
            required = False
        else:
            has_default = False
            default_value = None
            required = True

        param = {
            "name": param_name,
            "type": param_type,
            "required": required,
            "default": default_value if has_default else None,
        }
        result["parameters"].append(param)

    return result


def _get_default_api_url() -> str:
    """Get the default API URL based on PLATFORM_URL."""
    platform_url = os.getenv("PLATFORM_URL", "localhost")
    return f"http://{platform_url}:8000"


def execute_function(
    code: str,
    function_name: str,
    parameters: dict[str, Any],
    timeout_seconds: int = 30,
    api_base_url: str | None = None,
    auth_token: str | None = None,
) -> dict[str, Any]:
    """Execute function in isolated subprocess.

    Args:
        code: Python function code
        function_name: Name of the function to call
        parameters: Dictionary of parameters to pass
        timeout_seconds: Maximum execution time
        api_base_url: Base URL for Catalyst API. Defaults to PLATFORM_URL:8000.
        auth_token: Optional JWT token for API authentication.

    Returns:
        Dictionary with execution results
    """
    import re

    api_base_url = api_base_url or _get_default_api_url()
    start_time = time.time()

    # Validate function name to prevent command injection
    if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", function_name):
        return {
            "success": False,
            "error": f"Invalid function name: {function_name}",
            "result_type": "error",
            "execution_time_ms": int((time.time() - start_time) * 1000),
        }

    # Validate code first
    is_valid, error, warnings = validate_function_code(code)
    if not is_valid:
        return {
            "success": False,
            "error": error,
            "result_type": "error",
            "execution_time_ms": int((time.time() - start_time) * 1000),
        }

    # Create execution wrapper script
    wrapper_code = _create_wrapper_script(code, function_name, api_base_url, auth_token)

    # Write to temp file and execute
    script_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, encoding="utf-8"
        ) as f:
            f.write(wrapper_code)
            script_path = f.name

        # Execute in subprocess with environment that includes installed packages
        # Note: We validate imports via AST, so we can allow system packages
        env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": os.environ.get("PYTHONPATH", ""),  # Allow installed packages
            "HOME": os.environ.get("HOME", "/tmp"),
            "LANG": "en_US.UTF-8",
            "LC_ALL": "en_US.UTF-8",
            # Polars runtime compatibility
            "POLARS_RTCOMPAT": "1",
        }

        result = subprocess.run(
            ["python3", script_path, json.dumps(parameters)],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            env=env,
            cwd="/tmp",  # Restrict working directory
        )

        execution_time_ms = int((time.time() - start_time) * 1000)

        if result.returncode != 0:
            # Parse stderr for error message
            error_msg = result.stderr.strip() if result.stderr else "Execution failed"
            # Limit error message length
            if len(error_msg) > 1000:
                error_msg = error_msg[:1000] + "..."

            return {
                "success": False,
                "error": error_msg,
                "result_type": "error",
                "execution_time_ms": execution_time_ms,
            }

        # Parse stdout as JSON result
        try:
            output = json.loads(result.stdout)
            output["execution_time_ms"] = execution_time_ms
            if warnings:
                output["warnings"] = warnings
            return output
        except json.JSONDecodeError:
            return {
                "success": False,
                "error": f"Invalid output format: {result.stdout[:200]}",
                "result_type": "error",
                "execution_time_ms": execution_time_ms,
            }

    except subprocess.TimeoutExpired:
        execution_time_ms = int((time.time() - start_time) * 1000)
        return {
            "success": False,
            "error": f"Execution timed out after {timeout_seconds} seconds",
            "result_type": "error",
            "execution_time_ms": execution_time_ms,
        }
    except Exception as e:
        execution_time_ms = int((time.time() - start_time) * 1000)
        logger.error(f"Function execution error: {e}")
        return {
            "success": False,
            "error": str(e),
            "result_type": "error",
            "execution_time_ms": execution_time_ms,
        }
    finally:
        if script_path and os.path.exists(script_path):
            try:
                os.unlink(script_path)
            except Exception:
                pass


def _create_wrapper_script(
    code: str, function_name: str, api_base_url: str, auth_token: str | None = None
) -> str:
    """Create the wrapper script for function execution.

    Args:
        code: User's function code
        function_name: Name of the function to call
        api_base_url: Base URL for Catalyst API
        auth_token: Optional JWT token for API authentication

    Returns:
        Complete Python script as string
    """
    # Escape the code for inclusion in the wrapper
    escaped_api_url = api_base_url.replace("'", "\\'")
    escaped_auth_token = auth_token.replace("'", "\\'") if auth_token else ""

    wrapper = f'''#!/usr/bin/env python3
"""Catalyst function execution wrapper."""

import sys
import json
import traceback

# API Configuration
_API_BASE_URL = "{escaped_api_url}"
_AUTH_TOKEN = "{escaped_auth_token}" if "{escaped_auth_token}" else None

# ============================================================================
# Catalyst Helper Functions
# ============================================================================

def _get_headers():
    """Get headers for API requests including auth if available."""
    headers = {{"Content-Type": "application/json"}}
    if _AUTH_TOKEN:
        headers["Authorization"] = f"Bearer {{_AUTH_TOKEN}}"
    return headers


def load_table(table_path: str):
    """Load an Iceberg table as a Polars DataFrame.

    Args:
        table_path: Full table path (e.g., 'catalog.namespace.table')

    Returns:
        polars.DataFrame with table data
    """
    import polars as pl
    import urllib.request
    import urllib.error

    url = f"{{_API_BASE_URL}}/query/sql"
    sql = f"SELECT * FROM {{table_path}}"

    try:
        req = urllib.request.Request(
            url,
            data=json.dumps({{"sql": sql}}).encode("utf-8"),
            headers=_get_headers()
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            result = json.loads(resp.read().decode("utf-8"))

        if "data" not in result:
            raise ValueError(f"No data returned for table: {{table_path}}")

        return pl.DataFrame(result["data"])

    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8") if e.fp else str(e)
        raise ValueError(f"Failed to load table {{table_path}}: {{error_body}}")
    except urllib.error.URLError as e:
        raise ValueError(f"Failed to connect to Catalyst API: {{e.reason}}")


def query(sql: str):
    """Execute a SQL query and return results as a Polars DataFrame.

    Args:
        sql: SQL query string

    Returns:
        polars.DataFrame with query results
    """
    import polars as pl
    import urllib.request
    import urllib.error

    url = f"{{_API_BASE_URL}}/query/sql"

    try:
        req = urllib.request.Request(
            url,
            data=json.dumps({{"sql": sql}}).encode("utf-8"),
            headers=_get_headers()
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            result = json.loads(resp.read().decode("utf-8"))

        if "data" not in result:
            raise ValueError("Query returned no data")

        return pl.DataFrame(result["data"])

    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8") if e.fp else str(e)
        raise ValueError(f"Query failed: {{error_body}}")
    except urllib.error.URLError as e:
        raise ValueError(f"Failed to connect to Catalyst API: {{e.reason}}")


# ============================================================================
# User Function
# ============================================================================

{code}

# ============================================================================
# Execution
# ============================================================================

def _format_output(result):
    """Format the result for JSON output."""
    import polars as pl

    try:
        import pandas as pd
        has_pandas = True
    except ImportError:
        has_pandas = False
        pd = None

    # Handle DataFrame results
    if isinstance(result, pl.DataFrame):
        return {{
            "success": True,
            "result_type": "dataframe",
            "schema": [
                {{"name": c, "type": str(result[c].dtype)}}
                for c in result.columns
            ],
            "data": result.to_dict(as_series=False),
            "row_count": len(result)
        }}

    if has_pandas and isinstance(result, pd.DataFrame):
        # Convert pandas to polars for consistent output
        pl_df = pl.from_pandas(result)
        return {{
            "success": True,
            "result_type": "dataframe",
            "schema": [
                {{"name": c, "type": str(pl_df[c].dtype)}}
                for c in pl_df.columns
            ],
            "data": pl_df.to_dict(as_series=False),
            "row_count": len(pl_df)
        }}

    # Handle None
    if result is None:
        return {{
            "success": True,
            "result_type": "value",
            "data": None
        }}

    # Handle scalar values (make sure they're JSON serializable)
    try:
        json.dumps(result)
        return {{
            "success": True,
            "result_type": "value",
            "data": result
        }}
    except (TypeError, ValueError):
        # Try to convert to string
        return {{
            "success": True,
            "result_type": "value",
            "data": str(result)
        }}


if __name__ == "__main__":
    try:
        # Parse parameters from command line
        params = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {{}}

        # Call the user function
        result = {function_name}(**params)

        # Format and output result
        output = _format_output(result)
        print(json.dumps(output))

    except Exception as e:
        # Format error output
        error_output = {{
            "success": False,
            "result_type": "error",
            "error": str(e)
        }}
        print(json.dumps(error_output))
        sys.exit(1)
'''
    return wrapper
