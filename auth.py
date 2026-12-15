import hashlib
import hmac
import re
from sqlalchemy.orm import sessionmaker
from models import User, engine # Ensure this says User
from werkzeug.security import check_password_hash, generate_password_hash

Session = sessionmaker(bind=engine)


def hash_password(password):
    return generate_password_hash(str(password), method="pbkdf2:sha256")


def verify_password(stored_password, password):
    stored_password = str(stored_password or "")
    password = str(password or "")
    if re.fullmatch(r"[0-9a-fA-F]{64}", stored_password):
        return hmac.compare_digest(hashlib.sha256(password.encode()).hexdigest(), stored_password.lower()), True
    try:
        return check_password_hash(stored_password, password), False
    except (TypeError, ValueError):
        return False, False


def register_student(user_id, name, password):
    session = Session()
    existing = session.query(User).filter_by(user_id=user_id).first()
    if existing:
        session.close()
        return {"success": False, "message": "User ID already exists"}
    
    new_user = User(user_id=user_id, name=name, password=hash_password(password))
    session.add(new_user)
    session.commit()
    session.close()
    return {"success": True}

def login_student(user_id, password):
    session = Session()
    user = session.query(User).filter_by(user_id=user_id).first()
    if not user:
        session.close()
        return {"success": False, "message": "Invalid Credentials"}

    password_matches, legacy = verify_password(user.password, password)
    if not password_matches:
        session.close()
        return {"success": False, "message": "Invalid Credentials"}
    if legacy:
        user.password = hash_password(password)
        session.commit()
    res = {"success": True, "name": user.name, "student_id": user.user_id}
    session.close()
    return res