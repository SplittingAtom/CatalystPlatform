# catalyst-mlserver — the embedded inference engine for Model Deployments
# (spec fb278c86). Backs the builtin 'catalyst-mlserver' Container
# (supported_types: model).
#
# One image serves every deployment: the entrypoint pulls the PINNED model
# version from the serving control plane at startup (version-scoped pull
# token — no S3 credentials in pods), writes MLServer settings from the
# artifact's MLmodel flavors, and execs `mlserver start`. The baked tabular
# stack is also the pyfunc dependency fence: a pyfunc model deploys only if
# its requirements are satisfiable by THIS image (no startup pip installs).
#
# Everything is baked under /opt — the platform PVC convention mounts over
# /home/workspace (model pods use an emptyDir there, but stay clear anyway).
#
# Build + push (Forgejo runtime registry, NOT localhost:30500):
#   sudo docker build -t git.atom.splittingatom.io/catalyst-containers/catalyst-mlserver:latest \
#     docker/compute-runtimes/mlserver
#   sudo docker push git.atom.splittingatom.io/catalyst-containers/catalyst-mlserver:latest
FROM python:3.11-slim

ENV PIP_NO_CACHE_DIR=1 \
    PYTHONUNBUFFERED=1

# The pinned tabular stack (the pyfunc fence). MLServer runtimes pinned
# exactly; the model libraries pinned to the versions the fence advertises.
RUN pip install \
        mlserver==1.6.1 \
        mlserver-xgboost==1.6.1 \
        mlserver-sklearn==1.6.1 \
        mlserver-lightgbm==1.6.1 \
        mlserver-mlflow==1.6.1 \
        xgboost==2.1.4 \
        scikit-learn==1.5.2 \
        lightgbm==4.5.0 \
        pandas==2.2.3 \
        mlflow==2.17.2 \
    && pip freeze > /opt/baked-packages.txt

COPY entrypoint.py /opt/serving/entrypoint.py

# Non-root (workspace-image convention; uid 1000 matches the PVC chown).
RUN useradd -m -u 1000 workspace && mkdir -p /opt/model /opt/mlserver \
    && chown -R workspace:workspace /opt/model /opt/mlserver
USER workspace

EXPOSE 8080
ENTRYPOINT ["python", "/opt/serving/entrypoint.py"]
