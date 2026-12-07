# Spend Report Data Cleaning (SRDC)

A Django REST API service that performs AI-assisted spend report data cleaning — normalizing manufacturer names and processing invoice/PO header records. It runs as a persistent background service triggered via HTTP POST from internal Azure services.

## Documentation

Full project documentation is in the [`docs/`](docs/) folder:

| Document | Description |
|----------|-------------|
| [Architecture](docs/architecture.md) | System architecture, data flow, queue lifecycle, external integrations |
| [API Reference](docs/api-reference.md) | HTTP endpoints, request parameters, processing modes |
| [Cleanup Engine](docs/cleanup-engine.md) | Manufacturer lookup steps, UPC processing, queue management |
| [Library Functions](docs/library-functions.md) | Shared utility functions |
| [Configuration](docs/configuration.md) | Environment variables and `.env` setup |
| [Development Guide](docs/development-guide.md) | Local setup, running the server, code quality tools |


# 🚀 Getting Started

This guide will help you set up the project on your local machine for development and testing.

---

## ✅ Prerequisites

Before you begin, ensure you have the following installed:

- **Python 3.10.11**
- **pip** (Python package manager)
- **Git**
- Required environment files:
  - `.env`

```

### 🧪 2️⃣ Create a Virtual Environment (venv)

```bash
python -m venv venv
```

### ▶ 3️⃣ Activate the Virtual Environment

#### Windows
```bash
venv\Scripts\activate
```
#### Mac / Linux
```bash
source venv/bin/activate
```

### 📥 4️⃣ Install Required Packages
```bash
pip install -r requirements.txt
```

### 🔴 5️⃣ Run the Application

```bash
python manage.py runserver
```
# Python Code Standards

This project uses **Bandit**, **Ruff**, and **Codespell** to enforce **security, linting, and spelling standards**.

---

### 1️⃣ Bandit – Security Scan

**Install Bandit:**

```bash 
pip install bandit 
```

**Run Bandit Scan:**

```bash 
bandit -r . -c bandit.yaml
```
### 2️⃣ Ruff – Linting

**Install Ruff:**

```bash 
pip install ruff
```

**Run Ruff scan:**

```bash 
ruff check .
```

### 3️⃣ Codespell – Spelling Check

**Install Codespell:***

```bash 
pip install codespell
```

**Run Codespell scan:**

```bash 
codespell .
```