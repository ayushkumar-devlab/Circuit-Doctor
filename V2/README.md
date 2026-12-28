# Circuit Doc V2

### Circuit Trouble? Call Circuit Doc.

Your intelligent companion for understanding, diagnosing and solving technical problems.

<p align="center">
  <a href="https://circuit-doc-v2.vercel.app/">
    <strong>Explore the Live Application →</strong>
  </a>
</p>

---

## About

Circuit Doc is an intelligent electronics diagnostic companion built to help students understand circuits, identify components, investigate faults and learn how electronic systems work.

It combines AI-assisted understanding with deterministic engineering analysis to make complex technical problems easier to understand.

Rather than simply providing answers, Circuit Doc aims to explain the reasoning behind a diagnosis and help students learn along the way.

## Features

- **Circuit Image Analysis:** Upload a circuit photograph for component identification and analysis.
- **Guided Diagnostics:** Follow structured checks to investigate circuit problems.
- **AI-Powered Assistance:** Ask technical questions and receive contextual explanations.
- **Deterministic Engineering Analysis:** Apply predefined engineering calculations, validation rules and reference data.
- **Knowledge-Based Retrieval:** Retrieve relevant technical information to support explanations with references.
- **Agentic Circuit Diagnosis:** An AI agent uses controlled, read-only tools to investigate circuit information and provide explanations.
- **NE555 Example:** Explore a prepared NE555 astable timer circuit without requiring physical hardware.
- **Session Persistence:** Save and resume diagnostic sessions.

## How It Works

Circuit Doc brings together three complementary capabilities:

**1. AI Perception**

Helps interpret uploaded circuit photographs and identify relevant component information.

**2. Engineering Analysis**

Uses deterministic Python calculations and predefined validation rules for circuit-specific checks.

**3. Agentic Assistance**

Uses a controlled AI agent and retrieval-based knowledge system to investigate circuit data, retrieve technical references and explain diagnostic results.

The goal is to combine the flexibility of AI with the consistency of engineering fundamentals.

## Technology Stack

| Layer | Technologies |
|---|---|
| Frontend | React, TypeScript, Vite |
| Styling | Tailwind CSS |
| Backend | Python, FastAPI |
| AI | Google Gemini |
| Knowledge Retrieval | RAG, embeddings, cosine similarity |
| Database | SQLite, PostgreSQL |
| Testing | Pytest, Vitest, Playwright |

## Architecture

```text
                 CIRCUIT DOC V2
                       |
              React + TypeScript
                       |
                  FastAPI
                       |
          +------------+------------+
          |            |            |
      AI Perception  Engineering   Agentic
                     Analysis     Assistance
          |            |            |
          |        Deterministic    RAG
          |        Calculations      |
          +------------+------------+
                       |
                Diagnostic Results
                       |
              Explanations & Guidance
```

## Live Application

**Try Circuit Doc V2:**

https://circuit-doc-v2.vercel.app/

## Repository Structure

```text
Circuit-Doctor/
|
└── V2/
    |
    ├── backend/
    |   ├── app/
    |   ├── tests/
    |   └── requirements.txt
    |
    ├── frontend/
    |   ├── src/
    |   ├── e2e/
    |   ├── package.json
    |   └── index.html
    |
    └── README.md
```

## Run Locally

### Prerequisites

- Python 3.11
- Node.js and npm
- Git

### 1. Clone the Repository

```bash
git clone https://github.com/ayushkumar-devlab/Circuit-Doctor.git

cd Circuit-Doctor/V2
```

### 2. Start the Backend

Open a terminal:

```powershell
cd backend

py -3.11 -m venv .venv

.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt

uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### 3. Start the Frontend

Open a second terminal:

```powershell
cd V2/frontend

npm install

npm run dev -- --host 127.0.0.1
```

Open the application:

http://127.0.0.1:5173

Configure the required backend environment variables using the provided project configuration. Keep API keys and other secrets private.

## Testing

Circuit Doc V2 includes automated tests for backend functionality, frontend components and end-to-end student workflows.

**Frontend**

```bash
npm test

npx tsc --noEmit

npm run build

npm run test:e2e
```

**Backend**

```bash
pytest
```

## Project Vision

Technology should not feel intimidating.

Circuit Doc aims to make technical troubleshooting easier to understand by bringing together engineering fundamentals, intelligent assistance and practical explanations.

Whether it is a circuit behaving unexpectedly or a technical concept that is difficult to understand, the goal is to help turn confusion into clarity.

---

<p align="center">
  <strong>Circuit Doc V2</strong>
  <br />
  Circuit Trouble? Call Circuit Doc.
</p>
