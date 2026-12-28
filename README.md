# Circuit Doc

### Circuit Trouble? Call Circuit Doc.

**Your intelligent companion for understanding, diagnosing and solving technical problems.**

Circuit Doc is an AI-powered electronics assistant designed to make circuit understanding and troubleshooting easier for students and engineering enthusiasts.

The project has evolved through two versions: **V1**, which focuses on AI-powered circuit image analysis, and **V2**, which introduces advanced circuit diagnosis through AI, engineering-based analysis, knowledge retrieval, and agentic AI assistance.

---

## Live Applications

| Version | Live Demo | Documentation |
|:---:|---|---|
| **V1** | [Launch Circuit Doc V1](http://54.90.191.18:8501/) | [V1 README](README-V1.md) |
| **V2** | [Launch Circuit Doc V2](https://circuit-doc-v2.vercel.app/) | [V2 README](V2/README.md) |

---

# Circuit Doc V1
### AI-Powered Circuit Assistant

V1 is the first version of Circuit Doc, developed to help students understand electronic circuits through image-based analysis.

### Features

- Analyzes uploaded Arduino and breadboard circuit images.
- Identifies visible electronic components.
- Detects possible wiring issues.
- Provides simple troubleshooting guidance.
- Helps students understand their circuit configurations.

### Technology Stack

- Python
- Streamlit
- Amazon Bedrock – Nova Lite
- AI-powered image analysis

---

# Circuit Doc V2
### Intelligent Circuit Diagnosis

V2 takes Circuit Doc further with a modern web application and a more structured approach to circuit diagnosis.

It combines AI-assisted understanding with deterministic Python-based engineering checks, helping students investigate not just what might be wrong, but why.

### Features

- Modern and responsive web interface.
- AI-assisted circuit understanding and explanations.
- Multi-step agentic diagnosis using specialized tools.
- Deterministic engineering checks alongside AI reasoning.
- Retrieval-Augmented Generation (RAG) for component knowledge.
- NE555 timer calculations and pin-connection verification.
- Reference-backed explanations where supporting knowledge is available.
- Session persistence and recovery.
- Interactive diagnostic workspace for guided troubleshooting.

### Technology Stack

| Layer | Technologies |
|---|---|
| Frontend | React, TypeScript, Vite |
| Backend | Python, FastAPI |
| AI Integration | Google Gemini, configurable Groq integration |
| Diagnostics | Python-based engineering logic |
| Knowledge Retrieval | RAG, embeddings |
| Database | SQLite, PostgreSQL |
| Deployment | Vercel, Render |

### How V2 Works

Circuit Doc V2 combines AI-assisted understanding with deterministic engineering analysis.

Its diagnostic agent uses specialized tools to:

1. Search component knowledge.
2. Analyze circuit configurations.
3. Calculate NE555 timer parameters.
4. Verify component pin connections.
5. Compare student observations with expected circuit behaviour.

This approach combines AI reasoning with engineering-based validation to provide more structured troubleshooting assistance.

---

## V1 vs V2

| Area | V1 | V2 |
|---|---|---|
| Interface | Streamlit | React + TypeScript |
| Backend | Streamlit application | FastAPI |
| Circuit Understanding | AI-powered image analysis | AI-assisted perception and diagnosis |
| Troubleshooting | Basic guidance | Guided, multi-step diagnosis |
| Engineering Checks | Primarily AI-assisted | Deterministic Python analysis |
| Knowledge Support | AI-based responses | RAG-powered component knowledge |
| Architecture | Single application | Separate frontend and backend |

**V1 established the foundation for AI-assisted circuit troubleshooting. V2 expands that foundation into a more structured and intelligent diagnostic platform.**

---

## Getting Started

Choose the version you want to explore:

- **V1:** [Installation and Setup Guide](README-V1.md)
- **V2:** [Installation, Configuration and Setup Guide](V2/README.md)

Refer to the respective README files for dependencies, environment configuration, and execution instructions.

---

## Repository Structure

```text
Circuit-Doctor/
│
├── README.md
├── README-V1.md
├── app.py
├── requirements.txt
│
└── V2/
    ├── README.md
    ├── backend/
    └── frontend/
