"""What this application shows. Edit these three values; nothing here is a secret."""

# The deployed model: "<workspace>/<project>/<model name>".
MODEL = "your-workspace/your-project/your-model"

TITLE = "Predicted trips per day"

# Optional. One SELECT whose rows are shown under the prediction. Every table in
# it must be listed under app.lake_tables in foundry.yaml. Empty: no lake call.
LAKE_SQL = ""
