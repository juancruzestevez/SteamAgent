"""
Herramienta de RAG ligero on-the-fly con BM25 para consultar páginas de Wikis.

Usa parámetros tipados (``url`` y ``question``) para Tool Calling nativo, valida
que la URL sea pública (HTTP/HTTPS, bloqueando localhost/IPs locales) y mantiene
compatibilidad con el formato legado ``URL|pregunta``.
"""

from __future__ import annotations

import ipaddress
import logging
from urllib.parse import urlparse

from langchain_community.document_loaders import WebBaseLoader
from langchain_community.retrievers import BM25Retriever
from langchain_core.tools import StructuredTool
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class WikiQueryInput(BaseModel):
    url: str = Field(
        ...,
        description="URL completa (http/https) de la página o wiki a consultar.",
    )
    question: str = Field(
        ...,
        description="Pregunta concreta que deseas responder extrayendo fragmentos relevantes.",
    )


def _is_safe_public_url(url: str) -> bool:
    """Verifica que la URL sea HTTP/HTTPS y no apunte a direcciones locales/privadas."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False

    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False

    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".local"):
        return False

    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False
    except ValueError:
        # Es un dominio normal, no una IP literal
        pass

    return True


def read_and_search_wiki(url: str, question: str) -> str:
    """Extrae fragmentos relevantes de una página web larga usando BM25."""
    clean_url = url.strip()
    clean_question = question.strip()

    if not _is_safe_public_url(clean_url):
        return f"URL no permitida o inválida: '{clean_url}'. Debe ser un enlace público http:// o https://."

    try:
        logger.debug(
            "Iniciando RAG (BM25) on-the-fly para URL: %s, Pregunta: %s",
            clean_url,
            clean_question,
        )

        loader = WebBaseLoader(clean_url, requests_kwargs={"timeout": 12})
        docs = loader.load()

        if not docs:
            return f"No se pudo extraer texto de la URL: {clean_url}"

        text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=1000, chunk_overlap=200
        )
        splits = text_splitter.split_documents(docs)

        if not splits:
            return f"La página {clean_url} no contenía texto indexable."

        retriever = BM25Retriever.from_documents(splits)
        retriever.k = 3

        relevant_docs = retriever.invoke(clean_question)
        if not relevant_docs:
            return "No se encontró información relevante en esa página para tu pregunta."

        context = "\n\n---\n\n".join(
            doc.page_content.replace("\n", " ").strip() for doc in relevant_docs
        )
        return (
            f"Contexto extraído de la URL ({clean_url}) para responder a "
            f"'{clean_question}':\n\n{context}"
        )

    except Exception as e:
        logger.error("Error en RAG Tool: %s", e)
        return f"Error técnico al procesar la página web: {str(e)}"


def query_wiki_tool(query_string: str) -> str:
    """Wrapper compatible con formato legado ``URL|pregunta``."""
    parts = query_string.split("|", 1)
    if len(parts) != 2:
        return (
            "Error de formato. Usa exactamente este formato: URL|pregunta "
            "(ejemplo: https://wiki.com/page|como vencer al jefe)"
        )
    return read_and_search_wiki(parts[0], parts[1])


def get_rag_tools() -> list[StructuredTool]:
    """Devuelve las herramientas de RAG."""
    return [
        StructuredTool.from_function(
            func=read_and_search_wiki,
            name="read_and_search_wiki",
            description=(
                "Extrae respuestas precisas de una página web muy larga (como una Wiki "
                "de Fandom o Fextralife) sin cargar toda la página en contexto."
            ),
            args_schema=WikiQueryInput,
        )
    ]
