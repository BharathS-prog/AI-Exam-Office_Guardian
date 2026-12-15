from sqlalchemy import Column, Integer, String, DateTime, Text, create_engine
from sqlalchemy.orm import declarative_base
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "exam_guardian.db"

Base = declarative_base()
engine = create_engine(f"sqlite:///{DB_PATH}")

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    user_id = Column(String, unique=True, nullable=False)
    name = Column(String, nullable=False)
    role = Column(String, default="Student")  # Student or Faculty / Employee
    password = Column(String, nullable=False)

class Violation(Base):
    __tablename__ = "violations"
    id = Column(Integer, primary_key=True)
    session_id = Column(String, default="DEMO_SESSION")
    user_id = Column(String, nullable=False)
    violation_type = Column(String, nullable=False)
    score = Column(Integer, default=0)
    status = Column(String, default="PENDING")  # PENDING, REVIEWED, DISMISSED
    timestamp = Column(String, default=lambda: datetime.now().isoformat(timespec="seconds"))
    evidence_path = Column(String)

class BLEDevice(Base):
    __tablename__ = "ble_devices"
    id = Column(Integer, primary_key=True)
    session_id = Column(String, default="DEMO_SESSION")
    device_id = Column(String, nullable=False)
    signal_strength = Column(Integer, nullable=False)
    proximity_level = Column(String)
    last_seen = Column(String, default=lambda: datetime.now().isoformat(timespec="seconds"))

Base.metadata.create_all(engine)