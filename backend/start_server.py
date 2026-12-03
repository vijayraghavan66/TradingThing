"""Backend startup script"""

import asyncio
import os
import sys

# Add virtual environment to path if it exists
venv_path = os.path.join(os.path.dirname(__file__), ".venv")
if os.path.exists(venv_path):
    sys.path.insert(0, venv_path)

from app.main import app
from app.models.base import init_db
from app.core.logging import get_logger
from app.core.keychain import check_keychain_available, get_upstox_credentials

logger = get_logger(__name__)


def main():
    """Main entry point"""
    import uvicorn
    
    logger.info("Starting Paper Trading Backend...")
    logger.info("API documentation: http://localhost:8001/docs")
    logger.info("Health check: http://localhost:8001/health")
    
    # Check keychain status
    if check_keychain_available():
        api_key, api_secret, access_token = get_upstox_credentials()
        if api_key and api_secret and access_token:
            logger.info("✅ Upstox credentials found in macOS Keychain")
        else:
            logger.warning("⚠️  Upstox credentials not configured. Run: python -m app.cli set")
    else:
        logger.warning("⚠️  macOS Keychain not available")
    
    logger.info("\nPress Ctrl+C to stop")
    
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8001,
        reload=True,
        log_level="info",
    )


if __name__ == "__main__":
    main()
