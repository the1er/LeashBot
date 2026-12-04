FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py cards.py ./
COPY assets/fonts ./assets/fonts
COPY assets/sprites ./assets/sprites
RUN mkdir -p /data
ENV DB_PATH=/data/dogbot.db
CMD ["python", "-u", "bot.py"]
