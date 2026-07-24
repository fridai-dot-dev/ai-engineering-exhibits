"""RAG (Retrieval-Augmented Generation) system with multi-provider LLM support.

This module provides semantic search over Bill text and legislative documents
with support for:
- Ollama (self-hosted open-weight models) - PRIMARY
- OpenAI API - SECONDARY
- Anthropic API - SECONDARY
- Google Gemini API - SECONDARY

Designed for integration with the client's review dashboard for non-technical
users.
"""

import json
import logging
import pickle
from pathlib import Path
from typing import List, Dict, Any, Optional, Literal
import hashlib
from dataclasses import dataclass, asdict

import numpy as np
from sentence_transformers import SentenceTransformer

# Original import pulled a project-internal logging module; replaced with a
# plain stdlib logger so this file is readable standalone.
logger = logging.getLogger(__name__)


# Provider type definitions
LLMProvider = Literal["ollama", "openai", "anthropic", "google"]


@dataclass
class BillSection:
    """Represents a section of legislation."""
    section_number: str
    section_title: str
    section_text: str
    parent_section: Optional[str] = None  # For subsections
    metadata: Optional[Dict[str, Any]] = None
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)
    
    def get_full_reference(self) -> str:
        """Get full section reference (e.g., 'Section 42: Water Quality Standards')."""
        return f"Section {self.section_number}: {self.section_title}"


@dataclass
class ThemeSectionMapping:
    """Represents a user-defined mapping between theme and Bill sections."""
    theme_id: str
    theme_label: str
    relevant_section_ids: List[str]  # List of section numbers
    rationale: Optional[str] = None  # Why these sections are relevant
    auto_generated: bool = False  # True if AI-suggested, False if user-defined
    confidence_score: Optional[float] = None  # For AI-suggested mappings
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)


@dataclass
class RAGContext:
    """Retrieved context with provenance information."""
    theme_id: str
    theme_label: str
    retrieved_sections: List[BillSection]
    similarity_scores: List[float]
    retrieval_method: Literal["semantic", "predefined", "hybrid"]
    timestamp: str
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for dashboard display."""
        return {
            'theme_id': self.theme_id,
            'theme_label': self.theme_label,
            'retrieved_sections': [s.to_dict() for s in self.retrieved_sections],
            'similarity_scores': self.similarity_scores,
            'retrieval_method': self.retrieval_method,
            'timestamp': self.timestamp
        }


class LegislativeRAG:
    """RAG system for retrieving relevant legislative context.
    
    Supports multiple LLM providers and provides data structures for
    dashboard integration.
    
    Attributes:
        vector_store_path: Path to store/load vector index
        embedding_model: SentenceTransformer model for embeddings
        chunk_size: Size of text chunks for indexing
        chunk_overlap: Overlap between consecutive chunks
        sections: Dictionary of BillSection objects by section_number
        theme_section_mappings: User-defined theme-section relationships
    """
    
    def __init__(
        self,
        vector_store_path: str = "./vector_store",
        embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2",
        chunk_size: int = 500,
        chunk_overlap: int = 50
    ):
        """Initialize the RAG system.
        
        Args:
            vector_store_path: Directory to store vector indices
            embedding_model: HuggingFace model name for embeddings
            chunk_size: Number of words per chunk
            chunk_overlap: Number of words overlapping between chunks
        """
        self.vector_store_path = Path(vector_store_path)
        self.vector_store_path.mkdir(parents=True, exist_ok=True)
        
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        
        # Load embedding model
        logger.info(f"Loading embedding model: {embedding_model}")
        self.model = SentenceTransformer(embedding_model)
        
        # Storage for indexed documents
        self.chunks: List[Dict[str, Any]] = []
        self.embeddings: Optional[np.ndarray] = None
        self.is_indexed_flag = False
        
        # NEW: Structured section storage for dashboard
        self.sections: Dict[str, BillSection] = {}  # section_number -> BillSection
        
        # NEW: User-defined theme-section mappings
        self.theme_section_mappings: Dict[str, ThemeSectionMapping] = {}  # theme_id -> mapping
        
        # Try to load existing index
        self._load_index()
    
    def index_bill_sections_structured(
        self,
        sections: List[Dict[str, Any]],
        bill_metadata: Optional[Dict[str, Any]] = None
    ) -> None:
        """Index Bill sections with full structure for dashboard.
        
        Args:
            sections: List of sections with 'number', 'title', 'text'
            bill_metadata: Optional metadata about the Bill
            
        Example:
            sections = [
                {
                    'number': '1',
                    'title': 'Interpretation',
                    'text': 'In this Act...',
                    'parent_section': None
                },
                {
                    'number': '1A',
                    'title': 'Definitions',
                    'text': 'For the purposes...',
                    'parent_section': '1'
                }
            ]
        """
        base_metadata = bill_metadata or {}
        
        # Store structured sections
        for section_data in sections:
            section = BillSection(
                section_number=section_data.get('number', 'unknown'),
                section_title=section_data.get('title', ''),
                section_text=section_data.get('text', ''),
                parent_section=section_data.get('parent_section'),
                metadata=base_metadata
            )
            self.sections[section.section_number] = section
        
        logger.info(f"Stored {len(self.sections)} structured sections")
        
        # Index for semantic search
        documents = []
        for section_num, section in self.sections.items():
            formatted_text = f"{section.get_full_reference()}\n{section.section_text}"
            documents.append({
                'text': formatted_text,
                'metadata': {
                    **base_metadata,
                    'section_number': section.section_number,
                    'section_title': section.section_title,
                    'document_type': 'bill_section'
                }
            })
        
        self.index_documents(documents)
    
    def add_theme_section_mapping(
        self,
        theme_id: str,
        theme_label: str,
        section_numbers: List[str],
        rationale: Optional[str] = None,
        auto_generated: bool = False,
        confidence_score: Optional[float] = None
    ) -> ThemeSectionMapping:
        """Add or update a theme-section mapping.
        
        Args:
            theme_id: Unique theme identifier
            theme_label: Theme display name
            section_numbers: List of relevant section numbers
            rationale: Explanation of why sections are relevant
            auto_generated: Whether mapping was AI-suggested
            confidence_score: Confidence for AI-suggested mappings
            
        Returns:
            The created/updated mapping
        """
        mapping = ThemeSectionMapping(
            theme_id=theme_id,
            theme_label=theme_label,
            relevant_section_ids=section_numbers,
            rationale=rationale,
            auto_generated=auto_generated,
            confidence_score=confidence_score
        )
        
        self.theme_section_mappings[theme_id] = mapping
        logger.info(f"Added mapping for theme '{theme_label}' to {len(section_numbers)} sections")
        
        return mapping
    
    def get_theme_section_mapping(self, theme_id: str) -> Optional[ThemeSectionMapping]:
        """Get predefined mapping for a theme."""
        return self.theme_section_mappings.get(theme_id)
    
    def retrieve_context_hybrid(
        self,
        theme_id: str,
        theme_label: str,
        theme_description: str,
        use_predefined: bool = True,
        use_semantic: bool = True,
        top_k: int = 3,
        max_tokens: int = 2000
    ) -> RAGContext:
        """Retrieve context using hybrid approach (predefined + semantic).
        
        Args:
            theme_id: Theme identifier
            theme_label: Theme name
            theme_description: Theme description for semantic search
            use_predefined: Use user-defined mappings if available
            use_semantic: Use semantic search
            top_k: Number of sections for semantic search
            max_tokens: Maximum tokens in context
            
        Returns:
            RAGContext with retrieved sections and metadata
        """
        retrieved_sections = []
        similarity_scores = []
        retrieval_method = "semantic"
        
        # 1. Check for predefined mapping
        if use_predefined and theme_id in self.theme_section_mappings:
            mapping = self.theme_section_mappings[theme_id]
            for section_num in mapping.relevant_section_ids:
                if section_num in self.sections:
                    retrieved_sections.append(self.sections[section_num])
                    similarity_scores.append(1.0)  # Perfect match for predefined
            
            retrieval_method = "predefined" if not use_semantic else "hybrid"
        
        # 2. Semantic search (if enabled and needed)
        if use_semantic and len(retrieved_sections) < top_k:
            query = f"{theme_label}: {theme_description}"
            semantic_results = self.search_similar_chunks(query, top_k=top_k)
            
            for result in semantic_results:
                section_num = result['metadata'].get('section_number')
                if section_num and section_num in self.sections:
                    # Avoid duplicates
                    if not any(s.section_number == section_num for s in retrieved_sections):
                        retrieved_sections.append(self.sections[section_num])
                        similarity_scores.append(result['similarity'])
            
            if retrieval_method == "predefined":
                retrieval_method = "hybrid"
        
        # 3. Create RAG context
        from datetime import datetime
        
        context = RAGContext(
            theme_id=theme_id,
            theme_label=theme_label,
            retrieved_sections=retrieved_sections[:top_k],
            similarity_scores=similarity_scores[:top_k],
            retrieval_method=retrieval_method,
            timestamp=datetime.now().isoformat()
        )
        
        return context
    
    def format_context_for_llm(
        self,
        rag_context: RAGContext,
        max_tokens: int = 2000,
        provider: LLMProvider = "ollama"
    ) -> str:
        """Format RAG context for specific LLM provider.
        
        Args:
            rag_context: Retrieved context
            max_tokens: Maximum tokens to include
            provider: Target LLM provider
            
        Returns:
            Formatted context string
        """
        # Provider-specific formatting
        if provider == "ollama":
            header = "LEGISLATIVE CONTEXT:\n\n"
        elif provider == "openai":
            header = "# Legislative Context\n\n"
        elif provider == "anthropic":
            header = "<legislative_context>\n\n"
        elif provider == "google":
            header = "**Legislative Context:**\n\n"
        else:
            header = "LEGISLATIVE CONTEXT:\n\n"
        
        context_parts = []
        total_words = 0
        max_words = max_tokens  # Rough approximation
        
        for section, score in zip(rag_context.retrieved_sections, rag_context.similarity_scores):
            section_text = f"{section.get_full_reference()}\n{section.section_text}"
            section_words = len(section_text.split())
            
            if total_words + section_words > max_words:
                break
            
            # Add relevance indicator for semantic search
            if rag_context.retrieval_method in ["semantic", "hybrid"] and score < 1.0:
                relevance = "high" if score > 0.7 else "medium" if score > 0.5 else "low"
                context_parts.append(f"[Relevance: {relevance}]\n{section_text}")
            else:
                context_parts.append(section_text)
            
            total_words += section_words
        
        if not context_parts:
            return ""
        
        # Provider-specific footer
        if provider == "anthropic":
            footer = "\n</legislative_context>"
        else:
            footer = "\n---\n"
        
        context = header
        context += "Relevant Bill Sections:\n"
        context += "---\n"
        context += "\n\n".join(context_parts)
        context += footer
        
        return context
    
    def suggest_theme_section_mappings(
        self,
        themes: List[Dict[str, str]],
        top_k: int = 5,
        confidence_threshold: float = 0.5
    ) -> List[ThemeSectionMapping]:
        """AI-suggested theme-section mappings for user review.
        
        Args:
            themes: List of themes with 'topic_id', 'topic_label', 'topic_description'
            top_k: Number of sections to suggest per theme
            confidence_threshold: Minimum similarity score
            
        Returns:
            List of suggested mappings for user approval
        """
        suggested_mappings = []
        
        for theme in themes:
            query = f"{theme['topic_label']}: {theme['topic_description']}"
            results = self.search_similar_chunks(query, top_k=top_k)
            
            relevant_sections = []
            scores = []
            
            for result in results:
                if result['similarity'] >= confidence_threshold:
                    section_num = result['metadata'].get('section_number')
                    if section_num:
                        relevant_sections.append(section_num)
                        scores.append(result['similarity'])
            
            if relevant_sections:
                mapping = ThemeSectionMapping(
                    theme_id=theme['topic_id'],
                    theme_label=theme['topic_label'],
                    relevant_section_ids=relevant_sections,
                    rationale=f"AI-suggested based on semantic similarity (avg score: {np.mean(scores):.2f})",
                    auto_generated=True,
                    confidence_score=float(np.mean(scores))
                )
                suggested_mappings.append(mapping)
        
        return suggested_mappings
    
    def export_for_dashboard(self, output_path: str) -> Dict[str, Any]:
        """Export all RAG data for dashboard import.
        
        Args:
            output_path: Path to save JSON export
            
        Returns:
            Dictionary with all RAG data
        """
        export_data = {
            'sections': {
                num: section.to_dict() 
                for num, section in self.sections.items()
            },
            'theme_mappings': {
                theme_id: mapping.to_dict()
                for theme_id, mapping in self.theme_section_mappings.items()
            },
            'index_stats': self.get_index_stats(),
            'export_timestamp': __import__('datetime').datetime.now().isoformat()
        }
        
        with open(output_path, 'w') as f:
            json.dump(export_data, f, indent=2)
        
        logger.info(f"Exported RAG data to {output_path}")
        return export_data
    
    def import_from_dashboard(self, input_path: str) -> None:
        """Import theme-section mappings from dashboard.
        
        Args:
            input_path: Path to JSON file from dashboard
        """
        with open(input_path, 'r') as f:
            import_data = json.load(f)
        
        # Import theme mappings
        if 'theme_mappings' in import_data:
            for theme_id, mapping_data in import_data['theme_mappings'].items():
                mapping = ThemeSectionMapping(**mapping_data)
                self.theme_section_mappings[theme_id] = mapping
        
        logger.info(f"Imported {len(self.theme_section_mappings)} theme mappings from dashboard")
    
    # ============================================================
    # ORIGINAL METHODS (preserved for backward compatibility)
    # ============================================================
    
    def chunk_text(self, text: str, metadata: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Chunk text into overlapping segments."""
        words = text.split()
        chunks = []
        
        start = 0
        while start < len(words):
            end = start + self.chunk_size
            chunk_words = words[start:end]
            chunk_text = ' '.join(chunk_words)
            
            chunk_data = {
                'text': chunk_text,
                'metadata': {
                    **metadata,
                    'chunk_index': len(chunks),
                    'start_word': start,
                    'end_word': end
                }
            }
            chunks.append(chunk_data)
            
            start += (self.chunk_size - self.chunk_overlap)
        
        return chunks
    
    def index_documents(
        self,
        documents: List[Dict[str, Any]],
        force_reindex: bool = False
    ) -> None:
        """Index legislative documents for semantic search."""
        if self.is_indexed_flag and not force_reindex:
            logger.info("Index already exists. Use force_reindex=True to rebuild.")
            return
        
        logger.info(f"Indexing {len(documents)} documents...")
        
        self.chunks = []
        
        for doc in documents:
            text = doc.get('text', '')
            metadata = doc.get('metadata', {})
            
            if not text.strip():
                continue
            
            doc_chunks = self.chunk_text(text, metadata)
            self.chunks.extend(doc_chunks)
        
        logger.info(f"Created {len(self.chunks)} chunks")
        
        logger.info("Generating embeddings...")
        chunk_texts = [chunk['text'] for chunk in self.chunks]
        self.embeddings = self.model.encode(
            chunk_texts,
            show_progress_bar=True,
            convert_to_numpy=True
        )
        
        self.is_indexed_flag = True
        self._save_index()
        
        logger.info(f"Indexing complete. {len(self.chunks)} chunks indexed.")
    
    def retrieve_context(
        self,
        query: str,
        top_k: int = 3,
        max_tokens: int = 2000,
        min_similarity: float = 0.3
    ) -> str:
        """Retrieve relevant legislative context for a query."""
        if not self.is_indexed_flag:
            logger.warning("No documents indexed. Returning empty context.")
            return ""
        
        query_embedding = self.model.encode(query, convert_to_numpy=True)
        similarities = self._cosine_similarity(query_embedding, self.embeddings)
        top_indices = np.argsort(similarities)[-top_k:][::-1]
        
        top_indices = [idx for idx in top_indices if similarities[idx] >= min_similarity]
        
        if not top_indices:
            return ""
        
        context_parts = []
        total_words = 0
        max_words = max_tokens
        
        for idx in top_indices:
            chunk = self.chunks[idx]
            chunk_text = chunk['text']
            chunk_words = len(chunk_text.split())
            
            if total_words + chunk_words > max_words:
                break
            
            metadata = chunk['metadata']
            section_info = ""
            
            if 'section_number' in metadata:
                section_info = f"Section {metadata['section_number']}"
                if metadata.get('section_title'):
                    section_info += f": {metadata['section_title']}"
            
            if section_info:
                context_parts.append(f"{section_info}\n{chunk_text}")
            else:
                context_parts.append(chunk_text)
            
            total_words += chunk_words
        
        if not context_parts:
            return ""
        
        context = "LEGISLATIVE CONTEXT:\n\n"
        context += "Relevant Bill Sections:\n"
        context += "---\n"
        context += "\n\n".join(context_parts)
        context += "\n---\n"
        
        return context
    
    def search_similar_chunks(
        self,
        query: str,
        top_k: int = 10
    ) -> List[Dict[str, Any]]:
        """Search for similar chunks with similarity scores."""
        if not self.is_indexed_flag:
            return []
        
        query_embedding = self.model.encode(query, convert_to_numpy=True)
        similarities = self._cosine_similarity(query_embedding, self.embeddings)
        top_indices = np.argsort(similarities)[-top_k:][::-1]
        
        results = []
        for idx in top_indices:
            results.append({
                'chunk': self.chunks[idx]['text'],
                'similarity': float(similarities[idx]),
                'metadata': self.chunks[idx]['metadata']
            })
        
        return results
    
    def is_indexed(self) -> bool:
        """Check if documents are indexed."""
        return self.is_indexed_flag
    
    def get_index_stats(self) -> Dict[str, Any]:
        """Get statistics about the indexed documents."""
        if not self.is_indexed_flag:
            return {
                'indexed': False,
                'total_chunks': 0,
                'embedding_dimension': 0,
                'total_sections': 0,
                'total_mappings': 0
            }
        
        return {
            'indexed': True,
            'total_chunks': len(self.chunks),
            'embedding_dimension': self.embeddings.shape[1] if self.embeddings is not None else 0,
            'total_sections': len(self.sections),
            'total_mappings': len(self.theme_section_mappings),
            'model': self.model.get_sentence_embedding_dimension(),
            'chunk_size': self.chunk_size,
            'chunk_overlap': self.chunk_overlap
        }
    
    def _cosine_similarity(
        self,
        query_embedding: np.ndarray,
        document_embeddings: np.ndarray
    ) -> np.ndarray:
        """Compute cosine similarity."""
        query_norm = query_embedding / (np.linalg.norm(query_embedding) + 1e-10)
        docs_norm = document_embeddings / (
            np.linalg.norm(document_embeddings, axis=1, keepdims=True) + 1e-10
        )
        similarities = np.dot(docs_norm, query_norm)
        return similarities
    
    def _save_index(self) -> None:
        """Save index to disk."""
        index_file = self.vector_store_path / "index.pkl"
        
        index_data = {
            'chunks': self.chunks,
            'embeddings': self.embeddings,
            'sections': self.sections,
            'theme_section_mappings': self.theme_section_mappings,
            'chunk_size': self.chunk_size,
            'chunk_overlap': self.chunk_overlap,
            'model_name': self.model.get_sentence_embedding_dimension()
        }
        
        with open(index_file, 'wb') as f:
            pickle.dump(index_data, f)
        
        logger.info(f"Index saved to {index_file}")
    
    def _load_index(self) -> bool:
        """Load index from disk."""
        index_file = self.vector_store_path / "index.pkl"
        
        if not index_file.exists():
            logger.debug("No existing index found")
            return False
        
        try:
            with open(index_file, 'rb') as f:
                index_data = pickle.load(f)
            
            self.chunks = index_data['chunks']
            self.embeddings = index_data['embeddings']
            self.sections = index_data.get('sections', {})
            self.theme_section_mappings = index_data.get('theme_section_mappings', {})
            self.chunk_size = index_data['chunk_size']
            self.chunk_overlap = index_data['chunk_overlap']
            self.is_indexed_flag = True
            
            logger.info(f"Loaded index with {len(self.chunks)} chunks, {len(self.sections)} sections")
            return True
            
        except Exception as e:
            logger.error(f"Failed to load index: {e}")
            return False


