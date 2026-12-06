I need to add a new feature to the application:
the feature should work as a template and document builder (with model guiding).

# Pipeline:

1. Library

Storing and managing the templates in a dedicated tab. User should upload DOCX, PDF, or other supported formats categorize them, preview them, rename them, duplicate them, and archive old versions.

2. Choose or update a template

The user starts a new document from an existing template, uploads a new one. For updating, let the user choose between editing the existing output or starting a new version over it.

3. Information Workspace

A new interface comes out where the user should upload the information that should be filled into that template, paste text, and enter information through forms asked by the model.

4. Conversation

The user chats with the model to clarify details, correct information, choose a writing style, add missing content (if there is any), and approve information.

5. Validation

Display a checklist of required fields. Missing information, contradictions, misunderstanding , and unverified details. The user can approve the content or return to chat for corrections.

6. Document generation

Fill the template while preserving its structure, headings, tables, formatting, and layout wherever possible. Generate a new output rather than overwriting the original template. The model should be good at word skills to maximize work efficiency.

7. Preview and Quality Assurance

Show a document preview, flag empty placeholders, check formatting and page breaks, and verify the generated content matches the approved information.

8. Export

Export the finished document to supported formats, save the project, compare versions, and reopen it later to make updates without repeating the entire process.

# Model:

staying with the Qwen family and testing Qwen3-14B as the main upgrade candidate, while keeping Qwen3-8B as your baseline.

# Additional features (should be implemented while implementing the pipeline)

These features could make the system much more useful than a basic AI document filler.

1. Automatic template analysis

When a template is uploaded, the model identifies its sections, placeholders, tables, required fields, and formatting constraints. It then creates a reusable template profile.

Why: The user should not need to manually explain how every template works.

2. Persistent projects and autosave

Each document gets its own project workspace containing the template, source files, extracted information, chat history, generated versions, and approval status.

Why: Users can close the application and continue exactly where they left off.

3. Field-level editing

Every extracted or generated field should be editable individually. Users can lock approved fields so the model cannot change them during subsequent revisions.

Why: Regenerating an entire CV or proposal just to fix one paragraph is inefficient.

4. Version comparison and rollback

Keep versions such as Draft 1, Revised Proposal, and Final. Highlight added, removed, and modified content, with an option to restore any earlier version.

Why: It prevents accidental loss of approved work.

5. Document-specific modes

Offer presets for CVs, cover letters, business proposals, internship reports, contracts, and general documents.

Each mode can have its own validation rules, tone settings, required sections, and output formats.

Why: A CV needs different checks from a business proposal.

6. Source traceability

Link extracted facts to their original source file and, when possible, the page or paragraph where they were found.

Why: Users can verify important information rather than trusting unsupported model output.

7. Smart suggestions

The model can suggest missing CV sections, unclear proposal arguments, inconsistent dates, or opportunities to improve wording—but must distinguish suggestions from verified facts.

Why: It improves the document without silently inventing information.

8. Export validation

After generating the document, reopen or render the exported file to verify that its contents, fonts, tables, page breaks, and layout survived the export.

Why: A document that looks correct in the internal preview can still be broken in Word or PDF.

# Improve the conversational workflow

1. Understand the template

The model explains what information the template requires and identifies the fields it can fill automatically.

2. Gather information

The user uploads files or enters details. The model extracts what it can and asks only the necessary follow-up questions.

3. Review the information

Show a structured summary of the facts, unresolved questions, and proposed changes. The user can edit individual fields or respond naturally in chat.

4. Approve and generate

The model waits for explicit approval before creating the final document.

5. Refine the result

The user can say, for example, “Make the introduction more formal,” “Add the new internship,” or “Keep everything else unchanged.”
The model applies targeted edits and creates a new revision.

# Implementation Priorities

Priority and features

1. MVP — Essential

Template library, upload and select, project workspace, information uploads, conversational clarification, approval step, DOCX generation, export

2. Phase 2 — Reliability

Missing-field validation, template analysis, autosave, version history, preview, formatting checks

3. Phase 3 — Advanced

Source traceability, field locking, document comparison, document-specific intelligence, batch generation

4. Phase 4 — Automation

Reusable user profiles, recurring document updates, multi-template workflows, automatic suggestions
