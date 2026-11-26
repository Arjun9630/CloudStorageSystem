<div align="center">

# ☁️ CloudStore

**A production-grade personal cloud storage platform — secure, fast, and beautiful.**

[![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-Frontend-61DAFB?style=for-the-badge&logo=react&logoColor=black)](https://react.dev)
[![AWS S3](https://img.shields.io/badge/AWS%20S3-Storage-FF9900?style=for-the-badge&logo=amazons3&logoColor=white)](https://aws.amazon.com/s3/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Database-336791?style=for-the-badge&logo=postgresql&logoColor=white)](https://postgresql.org)

</div>

---

## 🔗 Live Demo

💡 **Take a look at the live site to see this project in action — I invite you to explore and experience it firsthand!**

[![Live Demo](https://img.shields.io/badge/LIVE%20DEMO-CloudStore-brightgreen?style=for-the-badge)](https://cloudstoragesystem-cjqn.onrender.com)

> Sign up for a free account — no payment info needed.

---

## 🖼️ Preview

<div align="center">

### Login & Authentication
<img src="docs/login.gif" alt="Login Preview" width="90%" />

### App Demo
<img src="docs/demo.gif" alt="CloudStore Demo" width="90%" />


</div>

---

## ✨ Features

### 📂 File Management
- Upload, download, rename, move, and delete files
- Inline preview for images, videos, PDFs, and audio
- Secure downloads via time-limited **AWS S3 presigned URLs**
- **Drag-and-drop** files into folders
- Star important files · Soft-delete to Trash

### 📁 Folders
- Create nested folder hierarchies
- **Pin up to 6 folders** to your dashboard for quick access
- Rename and delete folders freely

### 📊 Dashboard
- Live **storage usage** bar (256 MB quota per user)
- **Storage by file type** donut chart
- Recent files feed & pinned folders grid

### 🔑 Authentication
- Signup & Login with email + password
- **"Remember Me"** — persistent vs. session-only auth
- **Forgot / Reset Password** via email link (15-minute expiry)
- Protected routes with automatic login redirect

### 🧑‍💼 Admin Panel
- View all users with file counts and storage usage
- Delete users with full S3 file cleanup
- **Global DB ↔ S3 Sync** — audits and prunes stale records across all users

---

## 🔐 Security

CloudStore is built with a serious, multi-layered security architecture:

| Layer | What It Does |
|-------|-------------|
| **HttpOnly Cookies + Refresh Tokens** | Dual protection: short-lived (15-min) access tokens with rotating 7-day refresh tokens stored in HttpOnly, SameSite cookies (XSS-proof) |
| **Connection Pooling** | ThreadedConnectionPool with keepalives and automatic failover recovery across concurrent requests |
| **Anti-Malware & File Inspection** | Heuristic scanner inspecting magic bytes for disguised executables (MZ/PE, ELF, Mach-O), embedded scripts in SVGs, and macro exploits |
| **Persistent DB-Backed IP Bans** | Multi-worker and restart-proof IP banning storing violation records in PostgreSQL |
| **Strict CORS & Dynamic CSP** | Allowlisted origins only; Content-Security-Policy dynamically bounded to S3 media endpoints |
| **Security Headers** | HSTS, X-Frame-Options (DENY), X-XSS-Protection, Permissions-Policy on every response |
| **Attack Pattern Detection** | Pre-compiled regex scanner blocking SQLi, XSS, path traversal, and base64 injection attempts |
| **Automatic IP Banning** | IPs triggering 5 security violations (403/429) are auto-banned for 10 minutes |
| **Rate Limiting** | SlowAPI per-endpoint rate limits on all authentication flows |
| **bcrypt Password Hashing** | Salted hashing with strict password complexity requirements |
| **Row-Level Data Isolation** | Every query is scoped to the authenticated user ID — zero shared data namespace |
| **Monitoring & Tracing** | Structured JSON logging with X-Request-ID latency tracking and Sentry integration |

---

## 🛠️ Tech Stack

### Backend
![Python](https://img.shields.io/badge/Python%203.13-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-336791?style=flat-square&logo=postgresql&logoColor=white)
![AWS S3](https://img.shields.io/badge/AWS%20S3-FF9900?style=flat-square&logo=amazons3&logoColor=white)
![bcrypt](https://img.shields.io/badge/bcrypt-orange?style=flat-square)
![JWT](https://img.shields.io/badge/JWT-blueviolet?style=flat-square)
![SlowAPI](https://img.shields.io/badge/SlowAPI%20Rate%20Limiter-red?style=flat-square)
![Uvicorn](https://img.shields.io/badge/Uvicorn-ASGI-4B8BBE?style=flat-square)

### Frontend
![React](https://img.shields.io/badge/React%2018-61DAFB?style=flat-square&logo=react&logoColor=black)
![Vite](https://img.shields.io/badge/Vite-646CFF?style=flat-square&logo=vite&logoColor=white)
![TailwindCSS](https://img.shields.io/badge/Tailwind%20CSS-06B6D4?style=flat-square&logo=tailwindcss&logoColor=white)
![Radix UI](https://img.shields.io/badge/Radix%20UI-black?style=flat-square)
![Three.js](https://img.shields.io/badge/Three.js%20%2F%20R3F-000?style=flat-square&logo=threedotjs)
![Motion](https://img.shields.io/badge/Motion-purple?style=flat-square)
![Recharts](https://img.shields.io/badge/Recharts-22c55e?style=flat-square)
![React DnD](https://img.shields.io/badge/React%20DnD-orange?style=flat-square)

### Infrastructure
![Render](https://img.shields.io/badge/Render-46E3B7?style=flat-square&logo=render&logoColor=black)
![AWS S3](https://img.shields.io/badge/AWS%20S3-FF9900?style=flat-square&logo=amazons3)
![PostgreSQL](https://img.shields.io/badge/Managed%20PostgreSQL-336791?style=flat-square&logo=postgresql)

---

## 🚀 Getting Started (Local)

### Prerequisites
- Python 3.13+, Node.js 20+, pnpm
- PostgreSQL instance
- AWS S3 bucket
- SMTP credentials (for password reset emails)

### Setup

```bash
# 1. Clone the repo
git clone https://github.com/Arjun9630/CloudStorageSystem.git
cd CloudStorageSystem

# 2. Backend
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
# Add your .env file inside /backend (see below)
cd backend && uvicorn main:app --reload

# 3. Run automated tests (16 tests)
pytest tests/ -v

# 4. Frontend (new terminal, from project root)
npm install && npm run dev
```

### Environment Variables (`backend/.env`)

```env
DATABASE_URL=postgresql://user:password@host:5432/dbname
JWT_SECRET_KEY=your-secret-key
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
AWS_REGION=us-east-1
S3_BUCKET_NAME=your-bucket-name
CORS_ALLOWED_ORIGINS=http://localhost:5173
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=your-email@gmail.com
SMTP_PASSWORD=your-app-password
FRONTEND_URL=http://localhost:5173
```

---

<div align="center">

**Built with ❤️ using FastAPI · React · AWS S3 · PostgreSQL**

[![GitHub Stars](https://img.shields.io/github/stars/Arjun9630/CloudStorageSystem?style=social)](https://github.com/Arjun9630/CloudStorageSystem)

</div>
