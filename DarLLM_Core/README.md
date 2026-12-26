# DarLLM

DarLLM is a modular Windows desktop personal AI assistant. The application is model-agnostic: models are installed and managed independently from skills, tools, files, and UI features.

## Core architecture

```text
User
  |
  v
Main AI / Brain
  |
  +--> Skill / Tool / File Engine
  |
  +--> Specialist Model
  |        |
  |        +--> result
  |
  +<-------+
  |
  v
Final response to user
```

The Main AI is a configurable role, not a hard-coded model name. Model Manager owns model discovery, validation, loading, unloading, replacement, and deletion. A model becomes Main AI through configuration and can later be replaced without changing the application architecture.

Specialist models are not alternate conversational brains. They are delegated capabilities used by Main AI when a task genuinely requires them. The same boundary can host future OCR, coding, audio, video, web, database, and other capabilities.

Runtime backends are kept separate from model identity. The application-facing layer does not depend on a specific model vendor.

## Built-in engine

`app/providers/llama_cpp.py` answers with GGUF models through llama.cpp's `llama-server`, which `app/providers/llama_server.py` runs as a hidden child process: one model at a time, on 127.0.0.1 with a random port and key, started on first use and stopped after ten idle minutes. When it cannot start on the graphics card it starts on the processor. `app/core/model_system/gguf_library.py` finds the models in `Models/gguf`, in Ollama's store (read only) and among imported packages. `scripts/get_llama_cpp.py` installs one fixed, checksummed version. Without it, Core still works with Ollama alone.

`app/core/model_offers.py` is behind the models screen. It reads the RAM and the graphics card (`app/services/device_specs.py`) only after the user allowed it, picks the models of `app/resources/model_catalog.json` that suit them, and downloads one at a time (`app/core/model_system/downloads.py`): resumable, from an address with a fixed version, checked against its SHA-256. In the catalog `memory` is what a model takes with a context of 32,768 tokens and `active` the weights that one word needs; measure both when you add a model.

Ollama is optional. Core never opens it to look for models. While the chosen Ollama model is offline, the same model answers through the built-in engine.

## Attached files

`app/core/attachment_text.py` turns a file into text once, and `file_reader.py` keeps that text in `data/file_text` (200 MB at most) until the file changes. Files that fit are given to the model whole. From a longer one, `passages.py` picks the parts that match the question: a word search (BM25) with folded Arabic and English spellings and endings, page numbers the user names, and parts spread over the file for a summary. Before the search, the chat model is asked for more words to look for (`search_words.py`), so an Arabic question also finds an English page. Every later question searches the whole file again. No embedding model is used.

Pages without text are read as pictures by Tesseract (`ocr.py`): the `tesserocr` package and two language files that `scripts/get_tesseract.py` installs in `Engines/tesseract`. Without them a scan is reported as unreadable, with the reason.

`archive_text.py` reads zip and tar itself, and 7z and rar through libarchive (`libarchive.py`), which Windows 11 has as `archiveint.dll`. Names in an archive are never used as paths, and the number of files, their size and nesting are limited.

## Agent planning and execution

Main AI can return an Agent delegation for tasks that need multiple capability steps. The plan object is carried in the delegation's `arguments`, and each step names a registered tool, skill, or specialist. Agent preflight checks all targets and rejects confirmation-required capabilities before any step runs. Step dependencies and result references are validated before execution.

Each step exposes a result contract with status, data, error type, retryability, and metadata. Retry attempts default to two and can be configured with `DARLLM_AGENT_MAX_ATTEMPTS`. After an Agent failure, Main AI may propose one corrected plan only when the application explicitly allows it. Streaming sends the answer as it is written and hides delegation envelopes.

## Data

Runtime state is stored in the folder named by `DARLLM_DATA_DIR`. The launcher sets it to `Data` in the project folder. Without it, Core uses `%APPDATA%\DarLLM\data`. When Core is used as a library without a data folder, it uses `%APPDATA%\DarLLM`, and existing project-local conversations, memory, model registry, model packages, workspace files, and custom skill manifests are migrated on first launch. If a destination already exists, the project copy is preserved under `%APPDATA%\DarLLM\legacy_imports` for manual recovery.

User-installed skills under `data/skills` require application confirmation before their code can be imported and run.