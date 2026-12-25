"""Unit tests for core/pdf_builder.py, plugins/pdf_maker.py, and file:// guard."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pypdf

from actions import browser_control
from core import pdf_builder
from plugins import pdf_maker


_SAMPLE_MD = """# AI & ML Learning Roadmap

> A practical, project-first guide designed for steady weekly progress.

## Roadmap at a Glance

| Phase | Duration | Focus Area | Key Deliverable |
| --- | --- | --- | --- |
| Phase 1 | Weeks 1-4 | Python, Math & Data | Clean EDA notebook |
| Phase 2 | Weeks 5-8 | Classical ML | End-to-end predictor |
| Phase 3 | Weeks 9-14 | Deep Learning & NLP | Fine-tuned model |
| Phase 4 | Weeks 15-18 | LLMs, RAG & MLOps | Deployed AI app |

## Phase 1: Foundations

- **Python**: functions, OOP, list comprehensions, `numpy`, `pandas`
  - Nested bullet: practice *vectorized* operations daily
- **Linear Algebra & Stats**: vectors, matrices, probability, gradients
- [x] Install Python 3.12+ and Jupyter
- [ ] Complete 15 Python data exercises

Budget note: Most core resources cost ₹0 — paid tracks are optional. 🚀

### Quick Verification Snippet

```python
import numpy as np
x = np.array([1.0, 2.0, 3.0])
print("Mean:", x.mean())
```

1. Build one small project per phase.
2. Push clean notebooks to [GitHub](https://github.com/).
3. Write a 5-line README summarizing what failed & what worked.

---

## Next Steps

Focus on **shipping** working models before chasing paper theory.
"""


class TestPdfBuilder(unittest.TestCase):
    def test_render_rich_markdown_pdf_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "AI_ML_Test.pdf"
            res = pdf_builder.render_markdown_pdf(
                "AI & ML Learning Roadmap",
                _SAMPLE_MD,
                output_path=str(out),
                subtitle="Step-by-step roadmap with tables, code & checklist",
                sources=[
                    {"title": "Scikit-learn Guide", "url": "https://scikit-learn.org/stable/"},
                    {"title": "PyTorch Tutorials", "url": "https://pytorch.org/tutorials/"},
                ],
                open_after=False,
            )
            self.assertTrue(out.is_file())
            self.assertGreater(res["bytes"], 2000)
            self.assertGreaterEqual(res["pages"], 1)
            self.assertEqual(out.read_bytes()[:5], b"%PDF-")

            reader = pypdf.PdfReader(str(out))
            extracted = "\n".join((p.extract_text() or "") for p in reader.pages)
            self.assertIn("Roadmap at a Glance", extracted)
            self.assertIn("Scikit-learn Guide", extracted)
            self.assertIn("Sources & References", extracted)

    def test_verify_pdf_rejects_missing_and_fake(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope.pdf"
            with self.assertRaises(RuntimeError):
                pdf_builder.verify_pdf(missing)

            fake = Path(tmp) / "fake.pdf"
            fake.write_bytes(b"not a pdf at all" * 60)
            with self.assertRaises(RuntimeError):
                pdf_builder.verify_pdf(fake)

    def test_research_mode_falls_back_to_ollama_when_gemini_empty(self):
        fake_sources = [
            {
                "title": "DeepLearning.AI Roadmap",
                "snippet": "Structured ML and deep learning courses.",
                "url": "https://www.deeplearning.ai/",
            }
        ]
        ollama_md = (
            "## Executive Overview\n"
            "Learn AI/ML systematically over 16 weeks with daily hands-on coding.\n\n"
            "## Roadmap at a Glance\n"
            "| Phase | Duration | Focus |\n|---|---|---|\n| 1 | 4 wks | Python & Math |\n\n"
            "## 30-Day Quickstart Checklist\n"
            "- [ ] Set up venv and Jupyter\n"
            "- [ ] Run your first scikit-learn regression\n"
            "Practice consistently and ship a portfolio project every month."
        )
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "Research_Fallback.pdf"
            with (
                mock.patch("core.ollama_brain.is_internet_available", return_value=True),
                mock.patch("actions.web_search.search_results", return_value=fake_sources),
                mock.patch("core.gemini.text", return_value=""),
                mock.patch("core.pdf_builder._ollama_generate", return_value=ollama_md),
            ):
                res = pdf_builder.create_pdf(
                    "AI ML Research Guide",
                    content="",
                    output_path=str(out),
                    research=True,
                    open_after=False,
                )
            self.assertEqual(res["engine"], "ollama")
            self.assertEqual(res["sources_count"], 1)
            self.assertTrue(out.is_file())
            self.assertEqual(out.read_bytes()[:5], b"%PDF-")

    def test_plugin_contract_and_safety(self):
        self.assertEqual(pdf_maker.PLUGIN["name"], "pdf_maker")
        self.assertIn("title", pdf_maker.PLUGIN["parameters"]["required"])

        # Empty title handled honestly without raising
        err = pdf_maker.run({"title": ""}, player=None)
        self.assertIn("title", err.lower())

        # Direct create with player=None works cleanly
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "Plugin_Test.pdf"
            msg = pdf_maker.run(
                {
                    "title": "Plugin Smoke Test",
                    "content": _SAMPLE_MD,
                    "output_path": str(out),
                    "open_after": False,
                },
                player=None,
            )
            self.assertIn("verified", msg.lower())
            self.assertTrue(out.is_file())

    def test_browser_control_blocks_missing_file_url(self):
        missing_url = (Path.home() / "Downloads" / "__definitely_missing_jarvis_test__.pdf").as_uri()
        res = browser_control._open_native(missing_url, None)
        self.assertIn("status=failed", res)
        self.assertIn("does not exist", res)


if __name__ == "__main__":
    unittest.main()
