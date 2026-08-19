# ManhwaTools - Telegram Manga/Manhwa Downloader Bot

A production-ready Telegram bot for downloading and processing manga/manhwa chapters from multiple sources.

## Features

- Download single or multiple chapters from Naver Webtoon
- Automatic image merging and WebP conversion
- ZIP file creation and delivery
- Multi-user support with isolated storage
- Queue system for fair resource allocation
- Automatic cleanup of temporary files

## Prerequisites

- Python 3.12+
- Telegram Bot Token (from @BotFather)

## Local Development

1. Clone the repository:
```bash
git clone https://github.com/yourusername/telegram-manga-bot.git
cd telegram-manga-bot
```

2. Create a virtual environment:
```bash
python -m venv venv
source venv/bin/activate  # Linux/Mac
# or
venv\Scripts\activate  # Windows
```

3. Install dependencies:
```bash
pip install -r requirements.txt
```

4. Copy `.env.example` to `.env` and add your bot token:
```bash
cp .env.example .env
# Edit .env and add BOT_TOKEN=your_token_here
```

5. Run the bot:
```bash
python main.py
```

## Docker Development

1. Build the Docker image:
```bash
docker build -t manga-bot .
```

2. Run the container:
```bash
docker run -e BOT_TOKEN=your_token_here manga-bot
```

## Railway Deployment

1. Push your code to GitHub

2. Go to [Railway](https://railway.app) and create a new project

3. Connect your GitHub repository

4. Add the following environment variable in Railway dashboard:
```
BOT_TOKEN=your_token_here
```

5. Railway will automatically deploy your bot

### Railway Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `BOT_TOKEN` | (required) | Telegram bot token |
| `MAX_WORKERS` | 3 | Number of worker threads |
| `MAX_CONCURRENT_DOWNLOADS` | 10 | Max concurrent downloads |
| `MAX_ACTIVE_JOBS_PER_USER` | 1 | Max active jobs per user |
| `MAX_QUEUE_SIZE_PER_USER` | 3 | Max queued jobs per user |
| `MAX_CHAPTER_RANGE` | 50 | Max chapters per request |
| `DOWNLOAD_TIMEOUT` | 120 | Download timeout (seconds) |
| `REQUEST_TIMEOUT` | 30 | HTTP request timeout (seconds) |
| `JOB_TIMEOUT` | 3600 | Job timeout (seconds) |

## Usage

1. Start a conversation with your bot on Telegram

2. Send a Naver Webtoon URL:
```
https://comic.naver.com/webtoon/list?titleId=xxxx
```

3. Choose download type:
   - Single Chapter
   - Multiple Chapters

4. Enter chapter number(s):
   - Single: `125`
   - Range: `100-120`

5. Wait for the bot to process and send you the ZIP file

## Commands

- `/start` - Start the bot
- `/cancel` - Cancel current operation or active jobs
- `/status` - Check your recent jobs

## Architecture

```
Telegram Bot (aiogram 3.x)
        |
        v
    Job Queue (asyncio.Queue)
        |
        v
    Job Worker
        |
        +---> Manga Downloader (httpx + aiohttp)
        |
        +---> Image Processor (Pillow)
        |
        +---> ZIP Manager
        |
        v
    Telegram Upload
        |
        v
    Cleanup
```

## Project Structure

```
telegram-manga-bot/
├── main.py                 # Entry point
├── config/
│   ├── __init__.py
│   └── settings.py         # Configuration
├── database/
│   ├── __init__.py
│   └── database.py         # SQLite operations
├── services/
│   ├── __init__.py
│   ├── manga_downloader.py # Naver webtoon scraping
│   ├── image_processor.py  # Image processing
│   └── zip_manager.py      # ZIP creation
├── workers/
│   ├── __init__.py
│   ├── queue.py            # Job queue
│   └── worker.py           # Background processing
├── bot/
│   ├── __init__.py
│   ├── handlers.py         # Telegram handlers
│   └── keyboards.py        # Inline keyboards
├── storage/                # Temporary files (gitignored)
├── requirements.txt
├── Dockerfile
├── railway.json
├── .env.example
├── .gitignore
└── README.md
```

## License

MIT
