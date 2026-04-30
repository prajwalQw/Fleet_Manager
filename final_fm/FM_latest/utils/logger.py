import logging
import os
from datetime import datetime
from pathlib import Path
from config.settings import BASE_DIR


def setup_logger(name='warehouse_app', level=logging.INFO):
    """Setup application logger with file and console handlers"""

    # Create logs directory
    logs_dir = BASE_DIR / 'logs'
    logs_dir.mkdir(exist_ok=True)

    # Create logger
    logger = logging.getLogger(name)
    logger.setLevel(level)
    # Do not propagate to root logger to avoid duplicate / default-format console spam
    logger.propagate = False

    # Avoid duplicate handlers
    if logger.handlers:
        return logger

    # Create formatters
    file_formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(filename)s:%(lineno)d - %(message)s'
    )
    console_formatter = logging.Formatter(
        '%(levelname)s - %(message)s'
    )

    # File handler - daily rotation
    log_file = logs_dir / f"warehouse_app_{datetime.now().strftime('%Y%m%d')}.log"
    file_handler = logging.FileHandler(log_file, encoding='utf-8')
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(file_formatter)

    # Add only file handler to logger (no direct console logging)
    logger.addHandler(file_handler)

    return logger