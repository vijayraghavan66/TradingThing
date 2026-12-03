#!/bin/bash

# Paper Trading Web Application - Quick Start Script
# This script starts both backend and frontend services

set -e

echo "🚀 Starting Paper Trading Platform..."

# Get project root
PROJECT_ROOT="/Users/vijay-25589/Projects/PaperTradingWebapp"

# Kill existing processes
echo "📦 Cleaning up existing processes..."
pkill -f "uvicorn app.main:app" 2>/dev/null || true
pkill -f "next dev" 2>/dev/null || true
sleep 2

# Start Backend
echo "🐍 Starting Backend API on port 8001..."
cd "$PROJECT_ROOT/backend"
source venv/bin/activate
nohup python -m uvicorn app.main:app --host 0.0.0.0 --port 8001 > /tmp/backend.log 2>&1 &
BACKEND_PID=$!

# Wait for backend to be ready
echo "⏳ Waiting for backend to initialize..."
for i in {1..10}; do
    if curl -s http://localhost:8001/health > /dev/null 2>&1; then
        echo "✅ Backend is ready!"
        break
    fi
    sleep 1
done

# Verify backend
if ! curl -s http://localhost:8001/health > /dev/null 2>&1; then
    echo "❌ Backend failed to start. Check /tmp/backend.log"
    exit 1
fi

# Start Frontend in background
echo "⚛️  Starting Frontend on port 3000..."
cd "$PROJECT_ROOT/frontend"
npm run dev > /tmp/frontend.log 2>&1 &
FRONTEND_PID=$!

# Wait for frontend
echo "⏳ Waiting for frontend to initialize..."
for i in {1..15}; do
    if curl -s http://localhost:3000/ > /dev/null 2>&1; then
        echo "✅ Frontend is ready!"
        break
    fi
    sleep 1
done

# Verify frontend
if ! curl -s http://localhost:3000/ > /dev/null 2>&1; then
    echo "⚠️  Frontend may still be starting. Check /tmp/frontend.log"
fi

echo ""
echo "🎉 Paper Trading Platform is running!"
echo ""
echo "📊 Frontend: http://localhost:3000"
echo "🔌 Backend API: http://localhost:8001"
echo "📚 API Documentation: http://localhost:8001/docs"
echo ""
echo "📋 Process IDs:"
echo "   Backend: $BACKEND_PID"
echo "   Frontend: $FRONTEND_PID"
echo ""
echo "🛑 To stop: pkill -f 'uvicorn app.main:app' && pkill -f 'next dev'"
echo ""
echo "📝 Logs:"
echo "   Backend: tail -f /tmp/backend.log"
echo "   Frontend: tail -f /tmp/frontend.log"
echo ""

# Keep script running to show status
echo "Running services (press Ctrl+C to stop)..."
wait
