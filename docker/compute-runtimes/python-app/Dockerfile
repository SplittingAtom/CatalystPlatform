# python-app — generic Run-from-repo Python application runner.
#
# Backs the builtin 'python-app' Container (supported_types: application).
# The repo is cloned onto the PVC at /home/workspace by the provisioner's
# clone-repo init container; compute overrides the container command with
# ["sh", "-c", app_command], so this image ships no CMD/ENTRYPOINT — just
# the foundry-app-run bootstrap that the synthesized command invokes.
#
# Build + push: scripts/build-app-runtimes.sh
FROM git.atom.splittingatom.io/catalyst-containers/python3.12-ds:latest

COPY foundry-app-run /usr/local/bin/foundry-app-run
RUN chmod 0755 /usr/local/bin/foundry-app-run

USER workspace
WORKDIR /home/workspace
