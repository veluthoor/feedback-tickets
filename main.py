"""
Feedback Ticket System
Classifies game feedback and creates Plane.so tickets
Uses local file to track processed IDs (read-only MongoDB)
"""

import os
from dotenv import load_dotenv
load_dotenv()

import requests
from pymongo import MongoClient
from bson import ObjectId
from datetime import datetime

import google.generativeai as genai

# ============================================================
# CONFIGURATION
# ============================================================

MONGO_URI = os.getenv("MONGODB_URI")
MONGO_DB = os.getenv("MONGODB_DATABASE", "morpheus")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

PLANE_API_URL = os.getenv("PLANE_API_URL")
PLANE_API_KEY = os.getenv("PLANE_API_KEY")
PLANE_WORKSPACE_SLUG = os.getenv("PLANE_WORKSPACE_SLUG")
PLANE_PROJECT_ID = os.getenv("PLANE_PROJECT_ID")

ASSIGNEES = {
    # Parse comma-separated IDs
    "OPS": [x.strip() for x in os.getenv("ASSIGNEE_OPS", "").split(",") if x.strip()],
    "EXPERIENCE": [x.strip() for x in os.getenv("ASSIGNEE_EXPERIENCE", "").split(",") if x.strip()],
    "APP_TECH": [x.strip() for x in os.getenv("ASSIGNEE_APP_TECH", "").split(",") if x.strip()],
}

LABELS = {
    "OPS": os.getenv("LABEL_OPS"),
    "EXPERIENCE": os.getenv("LABEL_EXPERIENCE"),
    "APP_TECH": os.getenv("LABEL_APP_TECH"),
}

PROCESSED_FILE = "/opt/feedback-tickets/processed_ids.txt"
CUTOFF_DATE = datetime(2025, 11, 27, 0, 0, 0)

# ============================================================
# LOCAL TRACKING
# ============================================================

def load_processed_ids():
    try:
        with open(PROCESSED_FILE, 'r') as f:
            return set(line.strip() for line in f if line.strip())
    except FileNotFoundError:
        return set()

def save_processed_id(feedback_id):
    with open(PROCESSED_FILE, 'a') as f:
        f.write(f"{feedback_id}\n")

# ============================================================
# MONGODB CONNECTION
# ============================================================

def get_mongo_client():
    client = MongoClient(MONGO_URI)
    return client[MONGO_DB]

def get_facility_name(db, facility_id):
    if not facility_id:
        return "Unknown Facility"
    try:
        facility = db.facilities.find_one({"_id": ObjectId(facility_id)})
        return facility.get("name", "Unknown Facility") if facility else "Unknown Facility"
    except:
        return "Unknown Facility"

def get_sport_name(db, sport_id):
    if not sport_id:
        return "Unknown Sport"
    try:
        sport = db.sports.find_one({"_id": ObjectId(sport_id)})
        return sport.get("name", "Unknown Sport") if sport else "Unknown Sport"
    except:
        return "Unknown Sport"

def get_unprocessed_feedback(db, processed_ids):
    """
    Get feedback where:
    1. Rating < 3 (1 or 2 stars) AND has tags
    2. Rating = 4 AND has comment (will check if negative later)
    """
    query = {
        "status": "SUBMITTED",
        "submittedAt": {"$gte": CUTOFF_DATE},
        "$or": [
            # Low rating (1-2) with tags
            {
                "rating": {"$lt": 3},
                "tags": {"$exists": True, "$ne": []}
            },
            # 4-star with comment (check negativity later)
            {
                "rating": 4,
                "comment": {"$exists": True, "$ne": "", "$ne": None}
            }
        ]
    }
    feedbacks = list(db.feedbacks.find(query))
    return [f for f in feedbacks if str(f["_id"]) not in processed_ids]

# ============================================================
# GEMINI CLASSIFICATION
# ============================================================

def setup_gemini():
    genai.configure(api_key=GEMINI_API_KEY)
    return genai.GenerativeModel('gemini-2.0-flash')

def is_negative_feedback(model, comment):
    """Check if a 4-star comment contains negative feedback"""
    prompt = f"""Does this feedback comment contain any negative sentiment, complaints, or suggestions for improvement?

Comment: "{comment}"

Respond with ONLY one word: YES or NO"""

    try:
        response = model.generate_content(prompt)
        answer = response.text.strip().upper()
        return answer == "YES"
    except Exception as e:
        print(f"Error checking sentiment: {e}")
        return False  # Don't create ticket if unsure

def classify_feedback(model, comment, rating, sport, facility, tags):
    """Classify feedback into OPS, EXPERIENCE, or APP_TECH"""
    
    tags_str = ", ".join(tags) if tags else "None"
    
    prompt = f"""Classify this game feedback into exactly one category:

- **OPS**: Facility issues - cleanliness, equipment, AC/lights, court condition, parking, food/water, maintenance, infrastructure
- **EXPERIENCE**: Staff behavior, coaching quality, other players, noise, overcrowding, safety, atmosphere, service quality
- **APP_TECH**: Booking issues, app bugs, payment problems, notifications, wrong slot, refunds, technical errors, login issues

Feedback: "{comment if comment else 'No comment provided'}"
Rating: {rating}/4
Tags: {tags_str}
Sport: {sport}
Facility: {facility}

Respond with ONLY one word: OPS, EXPERIENCE, or APP_TECH"""

    try:
        response = model.generate_content(prompt)
        category = response.text.strip().upper()
        if category in ["OPS", "EXPERIENCE", "APP_TECH"]:
            return category
        print(f"Warning: Unexpected classification '{category}', defaulting to EXPERIENCE")
        return "EXPERIENCE"
    except Exception as e:
        print(f"Error classifying feedback: {e}")
        return "EXPERIENCE"

# ============================================================
# PLANE.SO TICKET CREATION
# ============================================================

def create_plane_ticket(feedback, category, sport_name, facility_name):
    headers = {
        "x-api-key": PLANE_API_KEY,
        "Content-Type": "application/json"
    }
    
    rating = feedback.get("rating", "N/A")
    title = f"[{category}] {facility_name} - {sport_name} - {rating}⭐ feedback"
    
    comment = feedback.get("comment", "No comment provided")
    tags = feedback.get("tags", [])
    tags_str = ", ".join(tags) if tags else "None"
    
    submitted_at = feedback.get("submittedAt", feedback.get("createdAt", "Unknown"))
    if isinstance(submitted_at, datetime):
        submitted_at = submitted_at.strftime("%Y-%m-%d %H:%M")
    
    description = f"""## Feedback Details

**Rating:** {rating}/4
**Sport:** {sport_name}
**Facility:** {facility_name}
**Tags:** {tags_str}
**Submitted:** {submitted_at}

---

## Customer Comment

{comment if comment else "_No comment provided_"}

---

## Reference IDs

- Feedback ID: `{feedback.get('_id')}`
- Booking ID: `{feedback.get('bookingId', 'N/A')}`
- User ID: `{feedback.get('userId', 'N/A')}`
"""

    assignee_ids = [uid for uid in ASSIGNEES.get(category, []) if uid]
    
    payload = {
        "name": title,
        "description_html": f"<p>{description}</p>",
        "priority": "high" if rating and rating <= 2 else "medium",
        "assignees": assignee_ids,
    }
    
    label_id = LABELS.get(category)
    if label_id:
        payload["labels"] = [label_id]
    
    url = f"{PLANE_API_URL}/api/v1/workspaces/{PLANE_WORKSPACE_SLUG}/projects/{PLANE_PROJECT_ID}/issues/"
    
    try:
        response = requests.post(url, json=payload, headers=headers)
        response.raise_for_status()
        ticket = response.json()
        print(f"✅ Created ticket: {ticket.get('id')} - {title}")
        return ticket
    except requests.exceptions.RequestException as e:
        print(f"❌ Error creating ticket: {e}")
        if hasattr(e, 'response') and e.response is not None:
            print(f"   Response: {e.response.text}")
        return None

# ============================================================
# MAIN PROCESS
# ============================================================

def process_feedback():
    print(f"\n{'='*60}")
    print(f"Feedback Ticket System - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Cutoff date: {CUTOFF_DATE}")
    print(f"{'='*60}\n")
    
    db = get_mongo_client()
    gemini_model = setup_gemini()
    processed_ids = load_processed_ids()
    
    print(f"Already processed: {len(processed_ids)} feedbacks")
    
    feedbacks = get_unprocessed_feedback(db, processed_ids)
    print(f"Found {len(feedbacks)} candidate feedback(s)\n")
    
    if not feedbacks:
        print("No new feedback to process. Exiting.")
        return
    
    processed = 0
    skipped = 0
    errors = 0
    
    for feedback in feedbacks:
        try:
            feedback_id = str(feedback["_id"])
            rating = feedback.get("rating")
            comment = feedback.get("comment")
            tags = feedback.get("tags", [])
            
            facility_name = get_facility_name(db, feedback.get("facilityId"))
            sport_name = get_sport_name(db, feedback.get("sportId"))
            
            print(f"Processing: {facility_name} - {sport_name}")
            print(f"  Rating: {rating}/4")
            print(f"  Tags: {tags}")
            print(f"  Comment: {str(comment)[:50] if comment else 'None'}...")
            
            # For 4-star ratings, check if comment is negative
            if rating == 4:
                if not is_negative_feedback(gemini_model, comment):
                    print(f"  ⏭️ Skipping: 4-star with no negative sentiment")
                    save_processed_id(feedback_id)  # Mark as processed to skip next time
                    skipped += 1
                    print()
                    continue
                print(f"  ⚠️ 4-star but has negative feedback")
            
            category = classify_feedback(
                gemini_model,
                comment,
                rating,
                sport_name,
                facility_name,
                tags
            )
            print(f"  Category: {category}")
            
            ticket = create_plane_ticket(feedback, category, sport_name, facility_name)
            
            if ticket:
                save_processed_id(feedback_id)
                processed += 1
            else:
                errors += 1
            
            print()
        
        except Exception as e:
            print(f"❌ Error processing feedback {feedback.get('_id')}: {e}")
            errors += 1
    
    print(f"\n{'='*60}")
    print(f"Summary: {processed} tickets created, {skipped} skipped, {errors} errors")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    process_feedback()
