import os

# Hide harmless library warnings (OpenCV backend notes) from console and log.
os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
