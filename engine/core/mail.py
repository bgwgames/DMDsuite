"""Core email. Two modes, same code path: outbox (practice - appends to a
local file, no network) and smtp (production). The mode lives in settings."""
import json
import os
import smtplib
from email.message import EmailMessage

class OutboxMailer:
    def __init__(self, path):
        self.path = path

    def send(self, to, subject, body):
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"to": to, "subject": subject, "body": body}) + "\n")

class SmtpMailer:
    def __init__(self, host, port, username, password, sender):
        self.host, self.port = host, port
        self.username, self.password, self.sender = username, password, sender

    def send(self, to, subject, body):
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.sender, to, subject
        msg.set_content(body)
        with smtplib.SMTP(self.host, self.port, timeout=30) as smtp:
            smtp.starttls()
            if self.username:
                smtp.login(self.username, self.password)
            smtp.send_message(msg)

def make_mailer(con, data_dir):
    cfg = db_get_mail_setting(con)
    if cfg.get("mode") == "smtp":
        return SmtpMailer(cfg["host"], int(cfg.get("port", 587)),
                          cfg.get("username", ""), cfg.get("password", ""),
                          cfg.get("sender", "dispatch@localhost"))
    return OutboxMailer(os.path.join(data_dir, "outbox.txt"))

def db_get_mail_setting(con):
    row = con.execute("SELECT value FROM settings WHERE key='mail'").fetchone()
    return json.loads(row["value"]) if row else {"mode": "outbox"}
