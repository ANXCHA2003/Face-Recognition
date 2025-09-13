# Use the official lightweight Python image.
# https://hub.docker.com/_/python
FROM python:3.12-slim

# Allow statements and log messages to be sent straight to the terminal
ENV PYTHONUNBUFFERED TRUE

# Install system dependencies required by dlib and other libraries
# build-essential and cmake are needed to compile dlib
# libgl1-mesa-glx is a common dependency for OpenCV/Pillow graphics operations on Debian
RUN apt-get update && apt-get install -y \
    build-essential \
    cmake \
    libgl1-mesa-glx \
    && rm -rf /var/lib/apt/lists/*

# Set the working directory in the container
WORKDIR /app

# Copy the requirements file into the container
COPY requirements.txt .

# Install the Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy the rest of the application code into the container
COPY . .

# Use gunicorn for the web server
# It's a production-ready WSGI server. The PORT environment variable is provided by Cloud Run.
CMD exec gunicorn --bind :$PORT --workers 1 --threads 8 --timeout 0 main:app
