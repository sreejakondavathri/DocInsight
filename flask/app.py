from flask import Flask, request, jsonify
from flask_cors import CORS
import fitz  # PyMuPDF
import pdfplumber
import numpy as np
import os
import csv
import threading
from sentence_transformers import SentenceTransformer
import faiss
import ollama

app = Flask(__name__)
CORS(app)

# ---- GLOBAL VARIABLES ----
EMBEDDING_MODEL = SentenceTransformer("all-MiniLM-L6-v2")
VECTOR_INDEX = None
DOCUMENT_CHUNKS = []


# ------------ TEXT & PDF EXTRACTION ----------------

def extract_text_from_pdf(path):
    text = ""
    try:
        pdf_doc = fitz.open(path)
        for page in pdf_doc:
            text += page.get_text()
    except:
        pass

    # Extract tables & text using pdfplumber
    try:
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages:
                extracted_text = page.extract_text()
                if extracted_text:
                    text += "\n" + extracted_text
    except:
        pass

    return text


def extract_text(path):
    if path.lower().endswith(".pdf"):
        return extract_text_from_pdf(path)
    elif path.lower().endswith(".txt"):
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    else:
        return ""


# --------------- CHUNKING ----------------

def chunk_text(text, chunk_size=500):
    words = text.split()
    chunks = []
    for i in range(0, len(words), chunk_size):
        chunk = " ".join(words[i:i + chunk_size])
        chunks.append(chunk)
    return chunks


# --------------- EMBEDDINGS + VECTORSTORE (FAISS) ----------------

def create_vectorstore(chunks):
    global VECTOR_INDEX, DOCUMENT_CHUNKS

    DOCUMENT_CHUNKS = chunks
    embeddings = EMBEDDING_MODEL.encode(chunks, convert_to_numpy=True)

    dimension = embeddings.shape[1]
    index = faiss.IndexFlatL2(dimension)
    index.add(embeddings)

    VECTOR_INDEX = index


def search_similar(query, top_k=3):
    if VECTOR_INDEX is None:
        return []

    q_embed = EMBEDDING_MODEL.encode([query], convert_to_numpy=True)
    distances, indices = VECTOR_INDEX.search(q_embed, top_k)

    results = [DOCUMENT_CHUNKS[i] for i in indices[0]]
    return results


# --------------- OLLAMA LLM CALL ----------------

def ollama_answer(question, context):
    message = (
        f"Answer the question using ONLY the given context.\n\n"
        f"Question: {question}\n\n"
        f"Context:\n{context}\n\n"
        f"Answer:"
    )

    response = ollama.chat(
        model="llama3",
        messages=[{"role": "user", "content": message}]
    )

    return response["message"]["content"]


# --------------- SUMMARIZER ----------------

def summarize_text(text):
    prompt = f"Summarize the following text:\n\n{text}"

    response = ollama.generate(
        model="llama3",
        prompt=prompt,
        options={"temperature": 0.5, "max_tokens": 300}
    )
    return response.get("response", "").strip()


# --------------- BACKGROUND PROCESSING ----------------

def process_file_background(path):
    text = extract_text(path)
    chunks = chunk_text(text)
    create_vectorstore(chunks)
    print("Vectorstore ready!")


# --------------- API ROUTES ----------------

@app.route("/upload", methods=["POST"])
def upload_file():
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400

    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "Empty filename"}), 400

    uploads_dir = os.path.abspath("uploads")
    os.makedirs(uploads_dir, exist_ok=True)

    file_path = os.path.join(uploads_dir, file.filename)
    file.save(file_path)

    # Summarize immediately
    text = extract_text(file_path)
    summary = summarize_text(text)

    # Background vectorstore creation
    threading.Thread(target=process_file_background, args=(file_path,)).start()

    return jsonify({"message": "File uploaded", "summary": summary})


@app.route("/ask", methods=["POST"])
def ask_question():
    global VECTOR_INDEX

    if VECTOR_INDEX is None:
        return jsonify({"error": "Document not processed yet. Please wait."}), 500

    user_query = request.json.get("query", "")

    retrieved_chunks = search_similar(user_query)
    context = "\n\n".join(retrieved_chunks)

    answer = ollama_answer(user_query, context)

    return jsonify({"answer": answer})


if __name__ == "__main__":
    app.run(debug=True)
