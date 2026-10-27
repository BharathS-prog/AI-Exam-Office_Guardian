import hashlib
from sqlalchemy.orm import sessionmaker
from models import User, engine # Ensure this says User

Session = sessionmaker(bind=engine)

def hash_password(password):
    return hashlib.sha256(str(password).encode()).hexdigest()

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
    user = session.query(User).filter_by(user_id=user_id, password=hash_password(password)).first()
    if not user:
        session.close()
        return {"success": False, "message": "Invalid Credentials"}
    
    res = {"success": True, "name": user.name, "student_id": user.user_id}
    session.close()
    return res