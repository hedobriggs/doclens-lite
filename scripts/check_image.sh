#!/bin/sh
# Checks a running DocLens Lite container end to end: sign-up, questions,
# metrics in Prometheus, and the Grafana dashboard.
# Usage: GRAFANA_PASSWORD=... sh scripts/check_image.sh
set -e
APP=${APP_URL:-http://localhost:8000}
GRAFANA=${GRAFANA_URL:-http://localhost:3000}
PROMETHEUS=${PROMETHEUS_URL:-http://localhost:9090}

echo "Waiting for the app..."
for i in $(seq 1 120); do curl -sf "$APP/" > /dev/null && break; sleep 5; done

ask() {
  curl -sf -b "$1" -X POST "$APP/api/ask" -H 'Content-Type: application/json' -d "{\"question\": \"$2\"}"
  echo
}

for user in alex jo sam; do
  jar=/tmp/$user.cookies
  curl -sf -c "$jar" -X POST "$APP/api/signup" -H 'Content-Type: application/json' \
    -d "{\"email\": \"$user@example.com\", \"password\": \"password-$user\"}"
  curl -sf -b "$jar" -X POST "$APP/api/sample"
  echo
done

ask /tmp/alex.cookies "Can I keep a cat?" | tee /tmp/answer.json
grep -q 'p\. ' /tmp/answer.json
ask /tmp/jo.cookies "How quickly must the landlord fix the heating?"
ask /tmp/sam.cookies "Is there a gym?"
ask /tmp/sam.cookies "How much is the deposit?"
ask /tmp/jo.cookies "Who pays council tax?"

echo "Checking that signing in is required..."
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$APP/api/sample")
[ "$code" = "401" ]

echo "Waiting for Prometheus to scrape the metrics..."
sleep 20
query() {
  curl -sf -u "admin:$GRAFANA_PASSWORD" -G \
    "$GRAFANA/api/datasources/proxy/uid/prometheus/api/v1/query" --data-urlencode "query=$1"
  echo
}
query doclens_users | tee /tmp/users.json
grep -q '"3"' /tmp/users.json
query 'sum(doclens_questions_total)'

echo "Checking the dashboard is installed and Grafana needs a password..."
curl -sf -u "admin:$GRAFANA_PASSWORD" "$GRAFANA/api/dashboards/uid/doclens-lite" > /dev/null
code=$(curl -s -o /dev/null -w '%{http_code}' "$GRAFANA/api/dashboards/uid/doclens-lite")
[ "$code" = "401" ]
echo "Checking Prometheus's own page works and needs the password..."
curl -sf -u "admin:$GRAFANA_PASSWORD" -G "$PROMETHEUS/api/v1/query" --data-urlencode "query=doclens_users" | grep -q '"3"'
curl -sf -u "admin:$GRAFANA_PASSWORD" "$PROMETHEUS/query" > /dev/null
code=$(curl -s -o /dev/null -w '%{http_code}' "$PROMETHEUS/api/v1/query?query=up")
[ "$code" = "401" ]
echo "All checks passed."
