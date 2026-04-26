#!/bin/bash

echo ""
echo "🎤  AI Interview Agent — Setup & Launch"
echo "======================================="

# Check Python
if ! command -v python3 &>/dev/null; then
  echo "❌  Python 3 not found. Please install it from https://python.org"
  exit 1
fi

# Check .env for API key
if grep -q "your_anthropic_api_key_here" .env 2>/dev/null; then
  echo ""
  echo "⚠️   ACTION REQUIRED: Open .env and paste your Anthropic API key."
  echo "     Get one at: https://console.anthropic.com/settings/keys"
  echo ""
  read -p "Press Enter once you've added the key, or Ctrl+C to exit..."
fi

# Install dependencies
echo ""
echo "📦  Installing dependencies…"
pip3 install -r requirements.txt -q

echo ""
echo "✅  Ready! Opening at http://localhost:5000"
echo "   (Press Ctrl+C to stop)"
echo ""

python3 app.py
