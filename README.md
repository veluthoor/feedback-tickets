cat > README.md << 'EOF'
# Feedback Ticket System

Automatically creates Plane.so tickets from customer feedback using AI classification.

## How it works

1. Polls MongoDB for new feedback (rating ≤2 with tags, or 4-star with negative comments)
2. Uses Gemini AI to classify: OPS, EXPERIENCE, or APP_TECH
3. Creates Plane ticket with appropriate label and assignees

## Setup
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your credentials
python main.py
```

## Cron (every 5 min)
```bash
*/5 * * * * /opt/feedback-tickets/venv/bin/python /opt/feedback-tickets/main.py >> /opt/feedback-tickets/cron.log 2>&1
```
