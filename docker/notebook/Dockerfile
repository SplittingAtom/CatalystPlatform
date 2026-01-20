# Catalyst Notebook Kernel Container
FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Install Python packages
COPY docker/notebook/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Install ipykernel for Jupyter
RUN python -m ipykernel install --user --name python3 --display-name "Python 3"

# Create notebooks directory
RUN mkdir -p /data/notebooks

# Set environment variables
ENV PYTHONUNBUFFERED=1
ENV POLARS_RTCOMPAT=1

# Expose port for kernel communication (if needed for external access)
EXPOSE 8888

# Default command - the kernel is managed by jupyter_client from the API
CMD ["python", "-c", "print('Notebook kernel container ready'); import time; time.sleep(86400)"]
