# ⚡ Circuit Doctor

### An AI-powered assistant for understanding and troubleshooting electronic circuits.

Circuit Doctor is a project I built to make electronics troubleshooting a little easier, especially for students and beginners who are still learning how circuits work.

Debugging a physical circuit is not always straightforward. A small wiring mistake, an incorrectly connected component, or an unfamiliar circuit configuration can take quite some time to identify.

Circuit Doctor uses AI-powered image analysis to help users examine a circuit, understand its visible components and connections, identify potential wiring issues, and get useful troubleshooting suggestions.

## What can it do?

- **Circuit Image Analysis:** Upload an image of an electronic circuit for AI-based analysis.
- **Component Identification:** Identify electronic components visible in the uploaded image.
- **Connection Inspection:** Examine visible wiring and connections to identify possible issues.
- **Troubleshooting Assistance:** Generate suggestions to help understand and investigate potential circuit problems.
- **Easy-to-Understand Explanations:** Present the analysis in a structured and beginner-friendly way.

## How it works

The application follows a simple workflow:

1. Upload an image of your electronic circuit.
2. The application processes the image and sends it for AI-powered analysis.
3. Amazon Bedrock with Nova Lite is used to understand the visual information.
4. The analysis identifies visible components, examines possible connection issues, and generates troubleshooting guidance.
5. The results are presented to the user.

The goal is not just to point out a possible problem, but also to help users understand what might be happening in their circuit.

## Technology Stack

| Technology | Purpose |
|---|---|
| Python | Application logic |
| Streamlit | User interface |
| Amazon Bedrock | AI model integration |
| Amazon Nova Lite | Multimodal circuit image analysis |

## Getting Started

You can run the project locally by following these steps.

### 1. Clone the repository

```bash
git clone https://github.com/ayushkumar-devlab/Circuit-Doctor.git
cd Circuit-Doctor
```

### 2. Create a virtual environment

```bash
python -m venv .venv
```

Activate it on Windows:

```powershell
.venv\Scripts\activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure AWS

Configure your AWS credentials using your preferred method.

Make sure your AWS account has the required Amazon Bedrock permissions and access to the Nova Lite model in a supported region.

Avoid putting AWS credentials directly into the source code or committing them to GitHub.

### 5. Run the application

```bash
streamlit run app.py
```

Open the local URL provided by Streamlit in your browser.

## A Note About AI-Generated Analysis

Circuit Doctor is designed to assist with learning and initial troubleshooting. Its analysis is based on the information visible in an uploaded image.

It cannot physically measure electrical quantities, verify hidden connections, or guarantee that a circuit is safe or functional. AI-generated suggestions should always be checked against circuit diagrams, component datasheets, and appropriate electrical measurements.

Always follow proper electrical safety practices when testing physical circuits.

## What's Next?

I am continuing to work on Circuit Doctor and exploring ways to make its analysis more reliable and useful.

The next stage is **Circuit Doctor V2**, where I am working on improving the overall architecture, diagnostic capabilities, and user experience.

## Author

**Ayush Kumar**

Electronics and Communication Engineering Student | Developer

- GitHub: [@ayushkumar-devlab](https://github.com/ayushkumar-devlab)
- Project Repository: [Circuit Doctor](https://github.com/ayushkumar-devlab/Circuit-Doctor)

---

## Copyright and Ownership

© 2026 **Ayush Kumar. All Rights Reserved.**

Circuit Doctor, including its original source code, project design, documentation, branding, and other original materials, is my intellectual property.

No part of this project may be copied, redistributed, modified, republished, or used for commercial purposes without my prior written permission.

Third-party libraries, frameworks, and services used in this project remain the property of their respective owners and are governed by their respective licences and terms.

**This repository is provided for educational and demonstration purposes. All rights to the original project work are reserved.**
