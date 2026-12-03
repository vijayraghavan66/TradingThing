# Paper Trading Frontend

Next.js frontend for AI-powered paper trading platform.

## Setup

```bash
# Install dependencies
npm install

# Copy environment file
cp .env.local.example .env.local

# Run development server
npm run dev
```

## Features

- Portfolio dashboard
- Open positions table
- P&L chart
- Quick trade panel
- Strategy leaderboard
- Market scanner
- Dark theme

## Tech Stack

- Next.js 14
- React 18
- TypeScript
- Tailwind CSS
- Recharts
- Lightweight Charts
- TanStack Query

## API Integration

The frontend proxies API requests to the backend at `http://localhost:8000/api`.
Configure `NEXT_PUBLIC_API_URL` in `.env.local` to change this.
