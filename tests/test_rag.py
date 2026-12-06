from unittest.mock import MagicMock, patch

from src.tools.rag import query_wiki_tool, read_and_search_wiki


@patch("src.tools.rag.WebBaseLoader")
@patch("src.tools.rag.BM25Retriever")
def test_read_and_search_wiki_success(mock_retriever, mock_loader):
    from langchain_core.documents import Document

    doc = Document(
        page_content="Para vencer a Margit usa el grillete.",
        metadata={"source": "fake"},
    )
    mock_loader_instance = MagicMock()
    mock_loader_instance.load.return_value = [doc]
    mock_loader.return_value = mock_loader_instance

    mock_retriever_instance = MagicMock()
    mock_retriever_instance.invoke.return_value = [doc]
    mock_retriever.from_documents.return_value = mock_retriever_instance

    result = read_and_search_wiki("https://eldenring.wiki.fextralife.com/Margit", "como vencer a margit")

    assert "Contexto extraído" in result
    assert "grillete" in result


def test_query_wiki_tool_invalid_format():
    result = query_wiki_tool("solo una URL sin pregunta")
    assert "Error de formato" in result


def test_read_and_search_wiki_blocks_private_urls():
    assert "URL no permitida" in read_and_search_wiki("http://localhost:8000/admin", "test")
    assert "URL no permitida" in read_and_search_wiki("http://127.0.0.1/secret", "test")
    assert "URL no permitida" in read_and_search_wiki("file:///etc/passwd", "test")
