#!/bin/bash

# Quick start script for Informinator

set -e

echo "=========================================="
echo "Informinator - Quick Start"
echo "=========================================="
echo ""

# Check if .env exists
if [ ! -f .env ]; then
    echo "Creating .env file from template..."
    cp .env.example .env
    echo ""
    echo "Please edit .env and set your SIGNAL_PHONE_NUMBER"
    echo "    Example: SIGNAL_PHONE_NUMBER=+1XXXXXXXXXX"
    echo ""
    echo "Edit .env with your preferred text editor, then re-run this script."
    echo "  macOS/Linux: nano .env"
    echo "  Windows: notepad .env"
    exit 0
fi

echo ""

# Build Docker images
echo "Building Docker images..."
docker-compose build

echo ""
echo "=========================================="
echo "Setup Complete!"
echo "=========================================="
echo ""
echo "Next steps:"
echo ""
echo "1. Link with Signal:"
echo "   ./link-device.sh"
echo ""
echo "2. Check status:"
echo "   docker-compose run --rm informinator python -m src.main status"
echo ""
echo "3. Start the daemon:"
echo "   docker-compose up -d"
echo ""
echo "4. View logs:"
echo "   docker-compose logs -f"
echo ""
echo "For more information, see README.md"
echo ""
