FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py auth.py feedback.py metrics.py review.py ./
COPY static static
COPY samples samples
EXPOSE 8000 9100
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
