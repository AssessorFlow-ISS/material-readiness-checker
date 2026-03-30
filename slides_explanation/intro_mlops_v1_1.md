# Slide 01 — Introduction to MLOps (v1.02) — Key Concepts

---

## 1. What is Machine Learning?

- Algorithms and statistical models that let computers perform tasks **without being explicitly programmed**
- A subset of AI
- The key idea: the system **learns from data** rather than following hardcoded rules

### ML Model Lifecycle (before MLOps)

```
Data Collection
  → Data Preparation & Processing
    → Select a suitable ML Algorithm
      → Train the model
        → Parameter Tuning
          → Model Evaluation
            → Model Deployment
```

This is the **traditional ML lifecycle** — mostly manual, done by data scientists. The problem: once the model is deployed, there's no automation for monitoring, retraining, or versioning. That's what MLOps solves.

---

## 2. What is MLOps?

**Definition:** Applying DevOps principles to the lifecycle of ML models — from development to production.

**Purpose:**
- Continuous delivery of ML solutions
- Reliable and scalable

Think of it this way: DevOps automates software delivery. MLOps automates **model** delivery. But models are harder than software because they depend on **data** (which changes) and their behavior **degrades over time** (drift).

---

## 3. Why MLOps? (4 Reasons)

### 3.1 Scaling
- **Volume:** More data, more experiments, more concurrent deployments
- **Velocity:** Faster iterations from idea to production
- **Variety:** Many model types (tabular, NLP, CV), online + batch, multiple languages
- **Value:** Cost efficiency and business SLAs

### 3.2 Transparency & Accountability
- **Accountability:** Centralized control and auditing of AI efforts. If something goes wrong, you can trace what happened
- **Transparency:** Know what models are deployed and what effect they have on the business

### 3.3 Collaboration Across Teams
- Data scientists, ML engineers, and operations teams need to work together
- Without collaboration, silos cause:
  - Misalignment between model development and production constraints
  - Slow deployment due to incompatible environments
  - Poor monitoring or retraining triggers

### 3.4 Continuous Improvement & Feedback Loop
- Continuous monitoring of model performance
- Ensures model is not degrading in production at defined periods

---

## 4. Five Key Components of MLOps

| Component | What It Covers |
|-----------|---------------|
| **Model Development** | Data engineering, feature engineering, experiment tracking, version control, training pipelines |
| **Model Deployment** | Model registry, CI/CD for ML, serving infrastructure (FastAPI), containerization (Docker + K8s) |
| **Monitoring** | Performance monitoring, data & concept drift detection, logging & alerts, retraining pipelines |
| **Iteration** | Continuous improvement cycle — monitor → detect issues → retrain → redeploy |
| **Governance** | Model explainability, auditability, access controls & security, ethical & bias evaluation |

---

## 5. The 7-Stage MLOps Lifecycle (Most Important Concept)

This is the **core framework** of the entire course. Everything else builds on this cycle:

```
1. Data Collection & Preparation
   │
   ▼
2. Experimentation & Development
   │
   ▼
3. Model Training Pipeline
   │
   ▼
4. Model Evaluation & Validation
   │
   ▼
5. Model Deployment
   │
   ▼
6. Model Monitoring
   │
   ▼
7. Model Retraining & Governance
   │
   └──────────────────────────────→ back to Step 1
```

**It's a continuous feedback loop** — insights from monitoring drive improvements in future iterations.

### Stage 1: Data Collection & Preparation
- **Tasks:** Data ingestion, cleaning, validation, labeling, feature engineering
- **Key principle:** "Garbage in, garbage out" — data quality is the foundation
- If your data is bad, no model architecture will save you

### Stage 2: Experimentation & Development
- **Tasks:** Model selection, hyperparameter tuning, cross-validation
- **Purpose:** Iterative development — try different models, compare results
- This is where data scientists spend most of their time

### Stage 3: Model Training
- **Tasks:** Batch or online training, pipeline automation, distributed training
- **Purpose:** Scalable, **reproducible** training pipelines
- Key word: **reproducible** — anyone should be able to re-run the same training and get the same result

### Stage 4: Model Evaluation & Validation
- **Tasks:** Error analysis (e.g., mean squared error), evaluate error scores
- **Purpose:** Ensure the model meets performance, robustness, and **ethical** standards
- This is the quality gate — model must pass before it can be deployed

### Stage 5: Model Deployment
- **Tasks:** Build REST API (e.g., FastAPI), Dockerization
- **Purpose:** Push the model into production with scalability and reliability
- The model isn't useful until it's serving predictions in production

### Stage 6: Model Monitoring
- **Tasks:** Monitor inputs & predictions, alert on degradation or anomalies, monitor system resource usage
- **Purpose:** Track for degrading model performance
- ML models **degrade silently** — unlike software bugs that crash, a model can slowly get worse without anyone noticing

### Stage 7: Model Maintenance & Retraining
- **Tasks:** Retraining with new data (scheduled or triggered), model versioning and rollback, continuous learning/feedback loops
- **Purpose:** Keep the model accurate over time
- This closes the loop — when monitoring detects degradation, retraining kicks in

---

## 6. DevOps vs MLOps

| Aspect | DevOps | MLOps |
|--------|--------|-------|
| **Focus** | Software applications | ML models / intelligent agents |
| **Main Artifacts** | Code + binaries | Code + **models** |
| **Testing** | Unit tests, integration tests | Model validation + data validation |
| **Retraining Needs** | No | **Yes** — models degrade over time |

The critical difference: **in DevOps, if you deploy the same code, it behaves the same forever.** In MLOps, even if you deploy the same model, its performance can degrade because the **data changes** (drift). This is why MLOps needs monitoring and retraining — concepts that don't exist in traditional DevOps.

---

## 7. Key Challenges in MLOps

| Challenge | Why It's Hard |
|-----------|--------------|
| **Data versioning** | Code changes are easy to track; data changes are not (datasets are huge, constantly changing) |
| **Experiment tracking** | Hundreds of training runs per model, hard to reproduce which run produced the best result |
| **Deployment** | Requires validation and explainability (not just "does it run?" but "does it make good predictions?") |
| **Monitoring & drift detection** | ML models degrade **silently** over time — no crash, no error, just slowly worse predictions |
| **Retraining automation** | Triggering, testing, and scaling retrains is complex — when to retrain? how to validate the new model? |
| **Governance & fairness** | Legal, ethical, and social implications — is the model biased? can you explain its decisions? |
| **Team alignment** | Data scientists, ML engineers, and ops teams use different skills and different tools |

---

## 8. Model Reproducibility

- The ability to **reproduce a model with the exact same results** from scratch
- Critical for: debugging, auditing, regulatory compliance, team collaboration
- Requires version control of:
  - **Code** (training scripts, preprocessing)
  - **Data** (exact dataset used)
  - **Environment** (Python version, library versions, Docker image)
  - **Hyperparameters** (learning rate, batch size, etc.)

Without reproducibility, you can't confidently deploy a model — because you can't prove it was trained correctly.

---

## 9. Model Scalability

Two dimensions of scaling:

### Scaling inference (handling production traffic)
- Transition from serving a few models to tens, hundreds, or thousands
- **Kubernetes auto-scaling** simplifies this — scale pods up/down based on demand
- Requires version control to know which model version each pod is serving

### Scaling training (training many models)
- Automated pipelines for model training
- Dynamic training parameters
- Experiment tracking to manage hundreds of runs
- Monitoring and feedback loop to know which models to retrain

---

## 10. Version Control & Model Registry

### Version Control for ML
- Just like software engineering — code versioning matters for ML too
- But ML adds **data versioning** — you need to track which exact dataset was used for each training run
- Crucial for reproducibility

### Model Registry
- **Centralized repository** for managing the lifecycle of ML models
- Each registered model has:
  - **Unique name** (e.g., "MaterialReadinessChecker")
  - **Version number** (v1, v2, v3...)
  - **Stage** (Development, Staging, Production)
- Allows tracking of version history — understand how models evolve over time
- Integrates with CI/CD workflows — automated promotion from Dev → Staging → Prod

---

## Summary — What to Remember

1. **MLOps = DevOps for ML models** — automates the lifecycle from development to production
2. **7-stage lifecycle** is a continuous loop: data → experiment → train → evaluate → deploy → monitor → retrain → repeat
3. **Key difference from DevOps:** ML models degrade silently (drift), so monitoring and retraining are essential
4. **Reproducibility** requires versioning code + data + environment + hyperparameters
5. **Model Registry** is the centralized hub for managing model versions and stages
6. **Governance** (explainability, auditability, bias evaluation) is not optional — it's a core component
