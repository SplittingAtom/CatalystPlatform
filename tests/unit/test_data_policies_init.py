"""Unit tests for core/data_policies/__init__.py — public re-exports."""

from core.data_policies import (
    EvalRequest,
    EvalResponse,
    EvalResult,
    ShieldClient,
    TableRef,
    get_shield_client,
)


class TestPublicExports:
    def test_shield_client_is_class(self):
        assert isinstance(ShieldClient, type)

    def test_get_shield_client_is_callable(self):
        assert callable(get_shield_client)

    def test_eval_request_is_class(self):
        assert isinstance(EvalRequest, type)

    def test_eval_result_is_class(self):
        assert isinstance(EvalResult, type)

    def test_eval_response_is_class(self):
        assert isinstance(EvalResponse, type)

    def test_table_ref_is_class(self):
        assert isinstance(TableRef, type)
