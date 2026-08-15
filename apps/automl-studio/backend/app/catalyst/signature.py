"""Build a Model Serving signature from a trained model's FeatureSpec.

The serving control plane requires a signature for bare-booster uploads:
{"inputs": [{"name", "type"}, ...], "outputs": [{"type"}]}. Only models
whose features are all numeric can be served this way — the platform's
MLServer runtime feeds raw columns to the booster with no preprocessing,
so categorical FeatureSpec columns (category codes, "Other" bucketing)
would silently disagree with training.
"""

from app.training.preprocessing import FeatureSpec


def deployable_reason(spec: FeatureSpec) -> str | None:
    """None when servable; otherwise a user-facing reason it isn't."""
    categorical = [f.name for f in spec.features if f.kind != "numeric"]
    if categorical:
        cols = ", ".join(categorical[:5])
        return (
            "This model uses category or date columns "
            f"({cols}) — the serving endpoint only supports models whose "
            "inputs are all numbers. You can still export the scoring kit."
        )
    return None


def build_signature(spec: FeatureSpec) -> dict:
    return {
        "inputs": [{"name": f.name, "type": "double"} for f in spec.features],
        "outputs": [{"type": "double"}],
    }
