import os, firebase_admin
from firebase_admin import credentials, firestore
from dotenv import load_dotenv
load_dotenv()
if not firebase_admin._apps:
    firebase_admin.initialize_app(credentials.Certificate(os.environ.get("FIREBASE_KEY_PATH", "serviceAccountKey.json")))
fs = firestore.client()
