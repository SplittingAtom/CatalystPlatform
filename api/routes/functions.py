"""Functions module API routes."""

import json
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from api.middleware.auth import get_current_user
from config.settings import get_app_db_uri
from core.function_executor import (
    execute_function,
    extract_function_name,
    parse_function_signature,
    validate_function_code,
)
from core.functions_repository import FunctionsRepository
from models.auth import CurrentUser
from models.functions import (
    Function,
    FunctionCreate,
    FunctionExecution,
    FunctionInvokeRequest,
    FunctionInvokeResponse,
    FunctionListFilters,
    FunctionListResponse,
    FunctionStatus,
    FunctionUpdate,
    FunctionValidateRequest,
    FunctionValidateResponse,
    FunctionVersion,
    FunctionVisibility,
    PlaygroundExecuteRequest,
    PlaygroundParameter,
    PlaygroundParseRequest,
    PlaygroundParseResponse,
)

router = APIRouter(prefix="/functions", tags=["Functions"])

# Repository instance (initialized on first use)
_repository: Optional[FunctionsRepository] = None


def get_repository() -> FunctionsRepository:
    """Get or create the Functions repository instance."""
    global _repository
    if _repository is None:
        connection_string = get_app_db_uri()
        if not connection_string:
            raise HTTPException(
                status_code=500,
                detail="Application database not configured",
            )
        _repository = FunctionsRepository(connection_string)
    return _repository


def get_config_repository():
    """Get the config repository for feature flag checks."""
    from core.config_repository import ConfigRepository

    connection_string = get_app_db_uri()
    if not connection_string:
        raise HTTPException(
            status_code=500,
            detail="Application database not configured",
        )
    return ConfigRepository(connection_string)


def require_functions_enabled():
    """Dependency to check if functions feature is enabled."""
    config_repo = get_config_repository()
    flag = config_repo.get_flag("functions_enabled")
    if not flag or not flag.enabled:
        raise HTTPException(
            status_code=404,
            detail="Functions feature is not enabled",
        )


def get_function_user_id(user: CurrentUser) -> UUID:
    """Get the correct user ID for functions operations.

    The functions table references users(id) - the internal user ID,
    not the Supabase auth ID.
    """
    return user.id


# ============================================================================
# Health Check (must be before /{function_id} routes to avoid path conflicts)
# ============================================================================


@router.get("/health")
def functions_health():
    """Check Functions module health."""
    repo = get_repository()
    db_ok = repo.health_check()

    # Check feature flag
    config_repo = get_config_repository()
    flag = config_repo.get_flag("functions_enabled")
    feature_enabled = flag.enabled if flag else False

    return {
        "status": "healthy" if db_ok else "unhealthy",
        "database": "connected" if db_ok else "disconnected",
        "feature_enabled": feature_enabled,
    }


# ============================================================================
# Code Validation (must be before /{function_id} routes)
# ============================================================================


@router.post("/validate", response_model=FunctionValidateResponse)
def validate_code(
    request: FunctionValidateRequest,
    _: None = Depends(require_functions_enabled),
):
    """Validate function code without saving."""
    is_valid, error, warnings = validate_function_code(request.code)
    return FunctionValidateResponse(
        valid=is_valid,
        error=error if not is_valid else None,
        warnings=warnings,
    )


# ============================================================================
# Playground Endpoints (must be before /{function_id} routes)
# ============================================================================


@router.post("/playground/parse", response_model=PlaygroundParseResponse)
def parse_playground_code(
    request: PlaygroundParseRequest,
    _: None = Depends(require_functions_enabled),
):
    """Parse function code to extract function name and parameters."""
    result = parse_function_signature(request.code)

    return PlaygroundParseResponse(
        function_name=result.get("function_name"),
        parameters=[
            PlaygroundParameter(
                name=p["name"],
                type=p["type"],
                required=p["required"],
                default=p["default"],
            )
            for p in result.get("parameters", [])
        ],
        docstring=result.get("docstring"),
        valid=result.get("valid", False),
        error=result.get("error"),
    )


@router.post("/playground/execute", response_model=FunctionInvokeResponse)
def execute_playground_code(
    request: PlaygroundExecuteRequest,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_functions_enabled),
    authorization: str | None = Header(None),
):
    """Execute arbitrary code without saving (playground mode)."""
    import os

    # Validate code first
    is_valid, error, warnings = validate_function_code(request.code)
    if not is_valid:
        return FunctionInvokeResponse(
            success=False,
            result_type="error",
            execution_time_ms=0,
            error=error,
        )

    # Extract function name from code
    function_name = extract_function_name(request.code)
    if not function_name:
        return FunctionInvokeResponse(
            success=False,
            result_type="error",
            execution_time_ms=0,
            error="Could not find function definition in code",
        )

    # Extract auth token for passing to function executor
    auth_token = None
    if authorization and authorization.startswith("Bearer "):
        auth_token = authorization[7:]  # Remove "Bearer " prefix

    # Execute the function
    api_port = os.getenv("API_PORT", "8000")
    api_base_url = f"http://localhost:{api_port}"

    result = execute_function(
        code=request.code,
        function_name=function_name,
        parameters=request.parameters,
        timeout_seconds=30,
        api_base_url=api_base_url,
        auth_token=auth_token,
    )

    return FunctionInvokeResponse(
        success=result.get("success", False),
        result_type=result.get("result_type", "error"),
        data=result.get("data"),
        schema_=result.get("schema"),
        row_count=result.get("row_count"),
        execution_time_ms=result.get("execution_time_ms", 0),
        error=result.get("error"),
    )


# ============================================================================
# Function CRUD Endpoints
# ============================================================================


@router.get("", response_model=FunctionListResponse)
def list_functions(
    scope: str = Query("my", description="Scope: my, group, public, all"),
    status: Optional[str] = Query(None, description="Filter by status"),
    search: Optional[str] = Query(None, description="Search in name, description, code"),
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(20, ge=1, le=100, description="Results per page"),
    sort_by: str = Query("updated", description="Sort by: updated, created, name, executions"),
    sort_order: str = Query("desc", description="Sort order: asc, desc"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_functions_enabled),
):
    """List functions with filters."""
    repo = get_repository()

    filters = FunctionListFilters(
        scope=scope,
        status=FunctionStatus(status) if status else None,
        search=search,
        page=page,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
    )

    return repo.list_functions(filters, get_function_user_id(user))


@router.post("", response_model=Function, status_code=201)
def create_function(
    function_data: FunctionCreate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_functions_enabled),
):
    """Create a new function."""
    repo = get_repository()

    # Validate code
    is_valid, error, _ = validate_function_code(function_data.code)
    if not is_valid:
        raise HTTPException(status_code=400, detail=f"Invalid code: {error}")

    # Validate group visibility
    if function_data.visibility == FunctionVisibility.GROUP:
        if not function_data.group_ids or len(function_data.group_ids) == 0:
            raise HTTPException(
                status_code=400,
                detail="At least one group_id required when visibility is 'group'",
            )

    return repo.create_function(function_data, get_function_user_id(user))


@router.get("/{function_id}", response_model=Function)
def get_function(
    function_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_functions_enabled),
):
    """Get a function by ID."""
    repo = get_repository()
    func = repo.get_function(function_id, get_function_user_id(user))

    if not func:
        raise HTTPException(status_code=404, detail=f"Function not found: {function_id}")

    return func


@router.put("/{function_id}", response_model=Function)
def update_function(
    function_id: UUID,
    update: FunctionUpdate,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_functions_enabled),
):
    """Update a function (owner only)."""
    repo = get_repository()

    # Validate code if provided
    if update.code is not None:
        is_valid, error, _ = validate_function_code(update.code)
        if not is_valid:
            raise HTTPException(status_code=400, detail=f"Invalid code: {error}")

    # Validate group visibility
    if update.visibility == FunctionVisibility.GROUP:
        if not update.group_ids or len(update.group_ids) == 0:
            raise HTTPException(
                status_code=400,
                detail="At least one group_id required when visibility is 'group'",
            )

    func = repo.update_function(function_id, update, get_function_user_id(user))
    if not func:
        raise HTTPException(
            status_code=404,
            detail=f"Function not found or you don't have permission: {function_id}",
        )

    return func


@router.delete("/{function_id}")
def delete_function(
    function_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_functions_enabled),
):
    """Delete a function (owner only)."""
    repo = get_repository()

    if not repo.delete_function(function_id, get_function_user_id(user)):
        raise HTTPException(
            status_code=404,
            detail=f"Function not found or you don't have permission: {function_id}",
        )

    return {"success": True, "message": f"Function {function_id} deleted"}


# ============================================================================
# Function Invocation Endpoints
# ============================================================================


@router.post("/{function_id}/invoke", response_model=FunctionInvokeResponse)
def invoke_function(
    function_id: UUID,
    request: FunctionInvokeRequest,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_functions_enabled),
    authorization: str | None = Header(None),
):
    """Invoke a function (requires enabled status and visibility access)."""
    repo = get_repository()
    user_id = get_function_user_id(user)

    # Get the function
    func = repo.get_function(function_id, user_id)
    if not func:
        raise HTTPException(status_code=404, detail=f"Function not found: {function_id}")

    # Check if function is enabled
    if func.status != FunctionStatus.ENABLED:
        raise HTTPException(
            status_code=400,
            detail=f"Function is not enabled (status: {func.status.value})",
        )

    # Check invocation permission
    if not repo.can_invoke(function_id, user_id):
        raise HTTPException(
            status_code=403,
            detail="You don't have permission to invoke this function",
        )

    # Validate required parameters
    for param in func.parameters:
        if param.required and param.name not in request.parameters:
            if param.default is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"Missing required parameter: {param.name}",
                )

    # Add defaults for missing optional parameters
    params = dict(request.parameters)
    for param in func.parameters:
        if param.name not in params and param.default is not None:
            params[param.name] = param.default

    # Extract function name from code
    function_name = extract_function_name(func.code)
    if not function_name:
        raise HTTPException(
            status_code=400,
            detail="Could not find function definition in code",
        )

    # Extract auth token for passing to function executor
    auth_token = None
    if authorization and authorization.startswith("Bearer "):
        auth_token = authorization[7:]  # Remove "Bearer " prefix

    # Execute the function
    import os

    api_port = os.getenv("API_PORT", "8000")
    api_base_url = f"http://localhost:{api_port}"

    result = execute_function(
        code=func.code,
        function_name=function_name,
        parameters=params,
        timeout_seconds=30,
        api_base_url=api_base_url,
        auth_token=auth_token,
    )

    # Log the execution
    result_preview = None
    if result.get("success") and result.get("data") is not None:
        try:
            result_preview = json.dumps(result["data"])[:1024]
        except (TypeError, ValueError):
            result_preview = str(result["data"])[:1024]

    repo.log_execution(
        function_id=function_id,
        executed_by=user_id,
        parameters=request.parameters,
        result_type=result.get("result_type", "error"),
        result_preview=result_preview,
        row_count=result.get("row_count"),
        execution_time_ms=result.get("execution_time_ms", 0),
        error_message=result.get("error"),
    )

    return FunctionInvokeResponse(
        success=result.get("success", False),
        result_type=result.get("result_type", "error"),
        data=result.get("data"),
        schema_=result.get("schema"),
        row_count=result.get("row_count"),
        execution_time_ms=result.get("execution_time_ms", 0),
        error=result.get("error"),
    )


@router.post("/{function_id}/test", response_model=FunctionInvokeResponse)
def test_function(
    function_id: UUID,
    request: FunctionInvokeRequest,
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_functions_enabled),
    authorization: str | None = Header(None),
):
    """Test a function (same as invoke but no execution logging)."""
    repo = get_repository()
    user_id = get_function_user_id(user)

    # Get the function
    func = repo.get_function(function_id, user_id)
    if not func:
        raise HTTPException(status_code=404, detail=f"Function not found: {function_id}")

    # For testing, owner can test even if disabled
    if not repo.is_owner(function_id, user_id):
        # Non-owners need same checks as invoke
        if func.status != FunctionStatus.ENABLED:
            raise HTTPException(
                status_code=400,
                detail=f"Function is not enabled (status: {func.status.value})",
            )
        if not repo.can_invoke(function_id, user_id):
            raise HTTPException(
                status_code=403,
                detail="You don't have permission to test this function",
            )

    # Add defaults for missing optional parameters
    params = dict(request.parameters)
    for param in func.parameters:
        if param.name not in params and param.default is not None:
            params[param.name] = param.default

    # Extract function name from code
    function_name = extract_function_name(func.code)
    if not function_name:
        raise HTTPException(
            status_code=400,
            detail="Could not find function definition in code",
        )

    # Extract auth token for passing to function executor
    auth_token = None
    if authorization and authorization.startswith("Bearer "):
        auth_token = authorization[7:]  # Remove "Bearer " prefix

    # Execute the function
    import os

    api_port = os.getenv("API_PORT", "8000")
    api_base_url = f"http://localhost:{api_port}"

    result = execute_function(
        code=func.code,
        function_name=function_name,
        parameters=params,
        timeout_seconds=30,
        api_base_url=api_base_url,
        auth_token=auth_token,
    )

    # No logging for test executions

    return FunctionInvokeResponse(
        success=result.get("success", False),
        result_type=result.get("result_type", "error"),
        data=result.get("data"),
        schema_=result.get("schema"),
        row_count=result.get("row_count"),
        execution_time_ms=result.get("execution_time_ms", 0),
        error=result.get("error"),
    )


# ============================================================================
# Version History Endpoints
# ============================================================================


@router.get("/{function_id}/versions", response_model=list[FunctionVersion])
def get_function_versions(
    function_id: UUID,
    limit: int = Query(50, ge=1, le=100, description="Maximum versions to return"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_functions_enabled),
):
    """Get version history for a function."""
    repo = get_repository()

    # Verify function exists and user can view it
    func = repo.get_function(function_id, get_function_user_id(user))
    if not func:
        raise HTTPException(status_code=404, detail=f"Function not found: {function_id}")

    return repo.get_versions(function_id, limit)


@router.post("/{function_id}/versions/{version}/restore", response_model=Function)
def restore_function_version(
    function_id: UUID,
    version: int,
    reason: Optional[str] = Query(None, description="Reason for restore"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_functions_enabled),
):
    """Restore a function to a specific version (owner only)."""
    repo = get_repository()

    func = repo.restore_version(function_id, version, get_function_user_id(user), reason)
    if not func:
        raise HTTPException(
            status_code=404,
            detail=f"Function {function_id} or version {version} not found, or you don't have permission",
        )

    return func


# ============================================================================
# Execution History Endpoints
# ============================================================================


@router.get("/{function_id}/executions", response_model=list[FunctionExecution])
def get_function_executions(
    function_id: UUID,
    limit: int = Query(50, ge=1, le=100, description="Maximum executions to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
    user: CurrentUser = Depends(get_current_user),
    _: None = Depends(require_functions_enabled),
):
    """Get execution history for a function (owner only)."""
    repo = get_repository()

    # Verify ownership
    if not repo.is_owner(function_id, get_function_user_id(user)):
        raise HTTPException(
            status_code=403,
            detail="Only the function owner can view execution history",
        )

    return repo.get_executions(function_id, limit, offset)
