# Documents

Start with the architecture if you want to know how it works, or with the evaluation if you want to know how well.

| Document | About | Read it for |
|---|---|---|
| [Architecture](architecture.md) | parts, life of a document, extraction, checks, security, scaling | the whole picture |
| [Decisions](decisions.md) | why not Redis, Tesseract, PyMuPDF, pandas, or a language model for everything | the reasons |
| [Database](database.md) | tables, and what is worth knowing about each | the data |
| [API](api.md) | endpoints with examples | connecting something to it |
| [Evaluation](evaluation.md) | accuracy, speed, failures, and how they were measured | the numbers |
| [Models and prompt](models.md) | what runs inside the product | licences, training data |
| [Test results](test-results.txt) | the last full run | every test by name |

**Seeing it:** the [demo](https://mdmusfiqurrahmanakib.github.io/crossfoot/demo.html) opens in the browser, the [walkthrough](https://mdmusfiqurrahmanakib.github.io/crossfoot/walkthrough.mp4) is a three minute video with captions, and [screens/](screens) has the pictures.

## Diagrams

### The parts

![Architecture](diagrams/architecture.svg)

### From words to fields

![Extraction](diagrams/extraction.svg)

### Database

![Schema](diagrams/schema.svg)
