import json
import uuid
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional
from app.db.database import get_db_connection

_JSON_FIELDS = ("tags", "bullet_points", "key_takeaways", "entities", "citations")


def dict_from_row(row: Any) -> Optional[Dict[str, Any]]:
    """Convert a PostgreSQL DictRow to a plain dict and decode JSON text columns."""
    if row is None:
        return None
    d = dict(row)
    for key in _JSON_FIELDS:
        if key in d and isinstance(d[key], str):
            try:
                d[key] = json.loads(d[key])
            except Exception:
                pass
    return d


def _fetch_one(query: str, params: tuple = ()) -> Optional[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(query, params)
        return dict_from_row(cursor.fetchone())
    finally:
        conn.close()


def _fetch_all(query: str, params: tuple = ()) -> List[Dict[str, Any]]:
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(query, params)
        return [dict_from_row(r) for r in cursor.fetchall()]
    finally:
        conn.close()


def _execute(query: str, params: tuple = ()) -> int:
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(query, params)
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


# ================= USER REPOSITORY =================
class UserRepository:
    @staticmethod
    def create_user(email: str, password_hash: str, full_name: str, role: str = "user", organization: str = "General") -> Dict[str, Any]:
        user_id = str(uuid.uuid4())
        created_at = datetime.utcnow().isoformat()
        clean_email = email.lower().strip()

        _execute(
            """
            INSERT INTO users (id, email, password_hash, full_name, role, is_active, organization, tier, created_at)
            VALUES (%s, %s, %s, %s, %s, 1, %s, 'Enterprise Pro', %s)
            """,
            (user_id, clean_email, password_hash, full_name, role, organization, created_at),
        )
        return UserRepository.get_by_id(user_id)

    @staticmethod
    def get_by_email(email: str) -> Optional[Dict[str, Any]]:
        clean_email = email.strip().lower()
        return _fetch_one("SELECT * FROM users WHERE LOWER(email) = LOWER(%s)", (clean_email,))

    @staticmethod
    def get_by_id(user_id: str) -> Optional[Dict[str, Any]]:
        return _fetch_one("SELECT * FROM users WHERE id = %s", (user_id,))

    @staticmethod
    def get_all_users() -> List[Dict[str, Any]]:
        return _fetch_all(
            "SELECT id, email, full_name, role, is_active, organization, tier, created_at FROM users ORDER BY created_at DESC"
        )

    @staticmethod
    def update_user_status(user_id: str, is_active: bool) -> bool:
        return _execute("UPDATE users SET is_active = %s WHERE id = %s", (1 if is_active else 0, user_id)) > 0

    @staticmethod
    def update_user_role(user_id: str, role: str) -> bool:
        return _execute("UPDATE users SET role = %s WHERE id = %s", (role, user_id)) > 0

    @staticmethod
    def update_password(email: str, password_hash: str) -> bool:
        clean_email = email.lower().strip()
        return _execute(
            "UPDATE users SET password_hash = %s WHERE LOWER(email) = LOWER(%s)",
            (password_hash, clean_email),
        ) > 0

    @staticmethod
    def delete_user(user_id: str) -> bool:
        """Permanently delete a user and all associated records from Supabase."""
        user = UserRepository.get_by_id(user_id)
        email = user.get("email", "").lower().strip() if user else None

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM chat_messages WHERE user_id = %s", (user_id,))
            cursor.execute("DELETE FROM summaries WHERE user_id = %s", (user_id,))
            cursor.execute("DELETE FROM documents WHERE user_id = %s", (user_id,))
            cursor.execute("DELETE FROM feedback WHERE user_id = %s", (user_id,))
            cursor.execute("DELETE FROM users WHERE id = %s", (user_id,))
            affected = cursor.rowcount > 0
            if email:
                cursor.execute("DELETE FROM password_resets WHERE LOWER(email) = LOWER(%s)", (email,))
                cursor.execute("DELETE FROM registration_otps WHERE LOWER(email) = LOWER(%s)", (email,))
                cursor.execute("DELETE FROM email_verifications WHERE LOWER(email) = LOWER(%s)", (email,))
            conn.commit()
            return affected
        finally:
            conn.close()


# ================= PASSWORD RESET REPOSITORY =================
class PasswordResetRepository:
    @staticmethod
    def create_reset_token(email: str) -> str:
        import secrets
        clean_email = email.lower().strip()
        token = secrets.token_urlsafe(32)
        reset_id = str(uuid.uuid4())
        created_at = datetime.utcnow().isoformat()
        expires_at = (datetime.utcnow() + timedelta(hours=2)).isoformat()

        _execute(
            """
            INSERT INTO password_resets (id, email, code, expires_at, used, created_at)
            VALUES (%s, %s, %s, %s, 0, %s)
            """,
            (reset_id, clean_email, token, expires_at, created_at),
        )
        return token

    @staticmethod
    def create_reset_code(email: str) -> str:
        import random
        clean_email = email.lower().strip()
        code = f"{random.randint(100000, 999999)}"
        reset_id = str(uuid.uuid4())
        created_at = datetime.utcnow().isoformat()
        expires_at = (datetime.utcnow() + timedelta(minutes=30)).isoformat()

        _execute(
            """
            INSERT INTO password_resets (id, email, code, expires_at, used, created_at)
            VALUES (%s, %s, %s, %s, 0, %s)
            """,
            (reset_id, clean_email, code, expires_at, created_at),
        )
        return code

    @staticmethod
    def verify_reset_token(token: str) -> Optional[str]:
        clean_token = token.strip()
        row = _fetch_one(
            "SELECT email FROM password_resets WHERE code = %s AND used = 0 ORDER BY created_at DESC LIMIT 1",
            (clean_token,),
        )
        return row["email"] if row else None

    @staticmethod
    def consume_reset_token(token: str) -> bool:
        clean_token = token.strip()
        _execute("UPDATE password_resets SET used = 1 WHERE code = %s", (clean_token,))
        return True

    @staticmethod
    def verify_and_use_code(email: str, code: str) -> bool:
        clean_email = email.lower().strip()
        clean_code = str(code).strip().replace(" ", "")

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, code FROM password_resets
                WHERE LOWER(email) = LOWER(%s) AND used = 0
                ORDER BY created_at DESC LIMIT 10
                """,
                (clean_email,),
            )
            for r in cursor.fetchall():
                stored_code = str(r["code"]).strip().replace(" ", "")
                if stored_code == clean_code:
                    cursor.execute("UPDATE password_resets SET used = 1 WHERE LOWER(email) = LOWER(%s)", (clean_email,))
                    conn.commit()
                    return True
            return False
        finally:
            conn.close()


# ================= EMAIL VERIFICATION REPOSITORY =================
class EmailVerificationRepository:
    @staticmethod
    def create_verification_token(email: str, full_name: str, password_hash: str, organization: str = "General") -> str:
        import secrets
        clean_email = email.lower().strip()
        token = secrets.token_urlsafe(32)
        record_id = str(uuid.uuid4())
        created_at = datetime.utcnow().isoformat()
        expires_at = (datetime.utcnow() + timedelta(hours=24)).isoformat()

        _execute(
            """
            INSERT INTO email_verifications (id, token, email, full_name, password_hash, organization, expires_at, used, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 0, %s)
            """,
            (record_id, token, clean_email, full_name, password_hash, organization, expires_at, created_at),
        )
        return token

    @staticmethod
    def get_by_token(token: str) -> Optional[Dict[str, Any]]:
        clean_token = token.strip()
        return _fetch_one("SELECT * FROM email_verifications WHERE token = %s AND used = 0", (clean_token,))

    @staticmethod
    def verify_and_activate(token: str) -> Optional[Dict[str, Any]]:
        clean_token = token.strip()
        record = EmailVerificationRepository.get_by_token(clean_token)
        if not record:
            return None

        clean_email = record["email"].lower().strip()
        full_name = record.get("full_name", "CognitiveDoc User")
        password_hash = record.get("password_hash", "")
        organization = record.get("organization", "General")

        _execute("UPDATE email_verifications SET used = 1 WHERE token = %s", (clean_token,))

        existing_user = UserRepository.get_by_email(clean_email)
        if existing_user:
            UserRepository.update_user_status(existing_user["id"], True)
            if password_hash:
                UserRepository.update_password(clean_email, password_hash)
            return UserRepository.get_by_email(clean_email)

        return UserRepository.create_user(
            email=clean_email,
            password_hash=password_hash,
            full_name=full_name,
            role="user",
            organization=organization,
        )


# ================= REGISTRATION OTP REPOSITORY =================
class RegistrationOTPRepository:
    @staticmethod
    def create_otp(email: str) -> str:
        import random
        clean_email = email.lower().strip()
        code = f"{random.randint(100000, 999999)}"
        otp_id = str(uuid.uuid4())
        created_at = datetime.utcnow().isoformat()
        expires_at = (datetime.utcnow() + timedelta(minutes=30)).isoformat()

        _execute(
            """
            INSERT INTO registration_otps (id, email, code, expires_at, used, created_at)
            VALUES (%s, %s, %s, %s, 0, %s)
            """,
            (otp_id, clean_email, code, expires_at, created_at),
        )
        return code

    @staticmethod
    def verify_and_use_otp(email: str, code: str) -> bool:
        clean_email = email.lower().strip()
        clean_code = str(code).strip().replace(" ", "")

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, code FROM registration_otps
                WHERE LOWER(email) = LOWER(%s) AND used = 0
                ORDER BY created_at DESC LIMIT 10
                """,
                (clean_email,),
            )
            for r in cursor.fetchall():
                stored_code = str(r["code"]).strip().replace(" ", "")
                if stored_code == clean_code:
                    cursor.execute("UPDATE registration_otps SET used = 1 WHERE LOWER(email) = LOWER(%s)", (clean_email,))
                    conn.commit()
                    return True
            return False
        finally:
            conn.close()


# ================= DOCUMENT REPOSITORY =================
class DocumentRepository:
    @staticmethod
    def create_document(user_id: str, filename: str, original_name: str, file_path: str,
                        file_type: str, file_size: int, char_count: int, word_count: int,
                        page_count: int, extracted_text: str, tags: List[str] = None) -> Dict[str, Any]:
        doc_id = str(uuid.uuid4())
        uploaded_at = datetime.utcnow().isoformat()
        tag_list = tags or ["Document", file_type.upper()]

        _execute(
            """
            INSERT INTO documents (id, user_id, filename, original_name, file_path, file_type,
                                   file_size, char_count, word_count, page_count, extracted_text, status, tags, uploaded_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'processed', %s, %s)
            """,
            (doc_id, user_id, filename, original_name, file_path, file_type, file_size, char_count, word_count, page_count, extracted_text, json.dumps(tag_list), uploaded_at),
        )
        return DocumentRepository.get_by_id(doc_id)

    @staticmethod
    def get_by_id(doc_id: str) -> Optional[Dict[str, Any]]:
        return _fetch_one("SELECT * FROM documents WHERE id = %s", (doc_id,))

    @staticmethod
    def get_user_documents(user_id: str) -> List[Dict[str, Any]]:
        return _fetch_all("SELECT * FROM documents WHERE user_id = %s ORDER BY uploaded_at DESC", (user_id,))

    @staticmethod
    def get_all_documents() -> List[Dict[str, Any]]:
        return _fetch_all(
            """
            SELECT d.*, u.email AS user_email, u.full_name AS user_name
            FROM documents d
            LEFT JOIN users u ON d.user_id = u.id
            ORDER BY d.uploaded_at DESC
            """
        )

    @staticmethod
    def delete_document(doc_id: str, user_id: Optional[str] = None) -> bool:
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            if user_id:
                cursor.execute("DELETE FROM summaries WHERE doc_id = %s AND user_id = %s", (doc_id, user_id))
                cursor.execute("DELETE FROM chat_messages WHERE doc_id = %s AND user_id = %s", (doc_id, user_id))
                cursor.execute("DELETE FROM documents WHERE id = %s AND user_id = %s", (doc_id, user_id))
            else:
                cursor.execute("DELETE FROM summaries WHERE doc_id = %s", (doc_id,))
                cursor.execute("DELETE FROM chat_messages WHERE doc_id = %s", (doc_id,))
                cursor.execute("DELETE FROM documents WHERE id = %s", (doc_id,))
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()


# ================= SUMMARY REPOSITORY =================
class SummaryRepository:
    @staticmethod
    def save_summary(doc_id: str, user_id: str, summary_type: str, length_type: str,
                     executive_summary: str, bullet_points: List[str], key_takeaways: List[str],
                     entities: List[str] = None, confidence_score: float = 0.95,
                     compression_ratio: float = 0.25, reading_time_saved_min: float = 5.0,
                     model_used: str = "Hybrid-TextRank-T5", language: str = "en") -> Dict[str, Any]:
        summary_id = str(uuid.uuid4())
        created_at = datetime.utcnow().isoformat()
        lang = language.lower().strip() if language else "en"

        _execute(
            """
            INSERT INTO summaries (id, doc_id, user_id, summary_type, length_type, executive_summary,
                                   bullet_points, key_takeaways, entities, confidence_score,
                                   compression_ratio, reading_time_saved_min, model_used, language, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                summary_id, doc_id, user_id, summary_type, length_type, executive_summary,
                json.dumps(bullet_points), json.dumps(key_takeaways), json.dumps(entities or []),
                confidence_score, compression_ratio, reading_time_saved_min, model_used, lang, created_at,
            ),
        )
        return SummaryRepository.get_by_id(summary_id)

    @staticmethod
    def get_by_id(summary_id: str) -> Optional[Dict[str, Any]]:
        return _fetch_one("SELECT * FROM summaries WHERE id = %s", (summary_id,))

    @staticmethod
    def get_by_doc_id(doc_id: str, language: Optional[str] = None) -> Optional[Dict[str, Any]]:
        target_lang = language.lower().strip() if language else None
        from app.services.nlp_engine import is_script_valid

        if target_lang:
            res = _fetch_one(
                "SELECT * FROM summaries WHERE doc_id = %s AND language = %s ORDER BY created_at DESC LIMIT 1",
                (doc_id, target_lang),
            )
        else:
            res = _fetch_one(
                "SELECT * FROM summaries WHERE doc_id = %s ORDER BY created_at DESC LIMIT 1",
                (doc_id,),
            )

        if not res:
            return None
        if target_lang and not is_script_valid(res.get("executive_summary", ""), target_lang):
            return None
        return res

    @staticmethod
    def get_user_summaries(user_id: str) -> List[Dict[str, Any]]:
        return _fetch_all(
            """
            SELECT s.*, d.original_name, d.file_type, d.word_count
            FROM summaries s
            JOIN documents d ON s.doc_id = d.id
            WHERE s.user_id = %s
            ORDER BY s.created_at DESC
            """,
            (user_id,),
        )


# ================= CHAT REPOSITORY =================
class ChatRepository:
    @staticmethod
    def add_message(doc_id: str, user_id: str, sender: str, message: str,
                    citations: List[Dict[str, Any]] = None, confidence_score: float = 0.92,
                    latency_ms: float = 120.0) -> Dict[str, Any]:
        msg_id = str(uuid.uuid4())
        created_at = datetime.utcnow().isoformat()

        _execute(
            """
            INSERT INTO chat_messages (id, doc_id, user_id, sender, message, citations, confidence_score, latency_ms, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (msg_id, doc_id, user_id, sender, message, json.dumps(citations or []), confidence_score, latency_ms, created_at),
        )
        return {
            "id": msg_id,
            "doc_id": doc_id,
            "user_id": user_id,
            "sender": sender,
            "message": message,
            "citations": citations or [],
            "confidence_score": confidence_score,
            "latency_ms": latency_ms,
            "created_at": created_at,
        }

    @staticmethod
    def get_doc_messages(doc_id: str, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if user_id:
            return _fetch_all(
                "SELECT * FROM chat_messages WHERE doc_id = %s AND user_id = %s ORDER BY created_at ASC",
                (doc_id, user_id),
            )
        return _fetch_all("SELECT * FROM chat_messages WHERE doc_id = %s ORDER BY created_at ASC", (doc_id,))

    @staticmethod
    def get_user_history(user_id: str) -> List[Dict[str, Any]]:
        return _fetch_all(
            """
            SELECT c.*, d.original_name
            FROM chat_messages c
            JOIN documents d ON c.doc_id = d.id
            WHERE c.user_id = %s
            ORDER BY c.created_at DESC
            LIMIT 50
            """,
            (user_id,),
        )


# ================= FEEDBACK REPOSITORY =================
class FeedbackRepository:
    @staticmethod
    def create_feedback(user_id: str, user_email: str, doc_id: Optional[str], rating: int, category: str, message: str) -> Dict[str, Any]:
        feedback_id = str(uuid.uuid4())
        created_at = datetime.utcnow().isoformat()

        _execute(
            """
            INSERT INTO feedback (id, user_id, user_email, doc_id, rating, category, message, status, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', %s)
            """,
            (feedback_id, user_id, user_email, doc_id, rating, category, message, created_at),
        )
        return {
            "id": feedback_id,
            "user_id": user_id,
            "user_email": user_email,
            "doc_id": doc_id,
            "rating": rating,
            "category": category,
            "message": message,
            "status": "pending",
            "created_at": created_at,
        }

    @staticmethod
    def get_all_feedback() -> List[Dict[str, Any]]:
        return _fetch_all("SELECT * FROM feedback ORDER BY created_at DESC")

    @staticmethod
    def update_status(feedback_id: str, status: str) -> bool:
        return _execute("UPDATE feedback SET status = %s WHERE id = %s", (status, feedback_id)) > 0


# ================= SYSTEM LOGS / TELEMETRY =================
class SystemLogRepository:
    @staticmethod
    def log_event(level: str, module: str, message: str, latency_ms: float = 0.0, memory_mb: float = 0.0) -> None:
        log_id = str(uuid.uuid4())
        created_at = datetime.utcnow().isoformat()
        try:
            _execute(
                "INSERT INTO system_logs (id, level, module, message, latency_ms, memory_mb, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (log_id, level, module, message, latency_ms, memory_mb, created_at),
            )
        except Exception:
            pass

    @staticmethod
    def get_recent_logs(limit: int = 50) -> List[Dict[str, Any]]:
        return _fetch_all("SELECT * FROM system_logs ORDER BY created_at DESC LIMIT %s", (limit,))
