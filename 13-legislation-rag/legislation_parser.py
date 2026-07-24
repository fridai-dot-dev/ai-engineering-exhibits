"""
NZ Legislation Parser - Extracts structured sections from Parliamentary Bills

Parses NZ Bills following Parliamentary Counsel Office (PCO) formatting conventions:
- Parts (Part 1, Part 2, etc.)
- Numbered clauses (1 Title, 2 Commencement, etc.)
- Sub-clauses (1), (2), (a), (b)
- Schedules

Reference: New Zealand's Parliamentary Counsel Office (PCO) drafting
conventions for Bills and secondary legislation.
"""

import re
import logging
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, asdict
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class ParsedSection:
    """Represents a parsed section of legislation."""
    number: str
    title: str
    text: str
    section_type: str  # 'part', 'clause', 'schedule', 'explanatory', 'contents'
    parent_section: Optional[str] = None
    page_number: Optional[int] = None
    
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class NZLegislationParser:
    """
    Parser for New Zealand Parliamentary Bills.
    
    Extracts structured sections from PDF text following PCO conventions.
    """
    
    # Regex patterns for NZ legislation structure
    PATTERNS = {
        # Part headers: "Part 1" or "Part 1\nAmendments to Part 2"
        'part': re.compile(
            r'^(Part\s+(\d+|[IVX]+))\s*\n?(.*?)(?=\n(?:Part\s+\d|Schedule|$))',
            re.MULTILINE | re.IGNORECASE
        ),
        
        # Numbered clauses: "1 Title", "2 Commencement", "4 Section 21A amended (description)"
        'clause': re.compile(
            r'^(\d+[A-Z]?)\s+([A-Z][^\n]+?)(?:\n|$)',
            re.MULTILINE
        ),
        
        # Schedule headers
        'schedule': re.compile(
            r'^(Schedule\s*\d*)\s*\n?(.*?)(?=\n(?:Schedule\s+\d|$))',
            re.MULTILINE | re.IGNORECASE
        ),
        
        # Page markers to strip: "-- 1 of 8 --"
        'page_marker': re.compile(r'--\s*\d+\s*of\s*\d+\s*--'),
        
        # Explanatory note section
        'explanatory': re.compile(
            r'(Explanatory\s+note|General\s+policy\s+statement)(.*?)(?=Clause\s+by\s+clause|Contents|Part\s+\d|\d+\s+Title)',
            re.DOTALL | re.IGNORECASE
        ),
        
        # Clause by clause analysis
        'clause_analysis': re.compile(
            r'(Clause\s+by\s+clause\s+analysis)(.*?)(?=Contents|Part\s+\d|\d+\s+Title)',
            re.DOTALL | re.IGNORECASE
        ),
        
        # Contents/Table of contents
        'contents': re.compile(
            r'^Contents\s*\n(.*?)(?=\n(?:The\s+Parliament|Part\s+\d|\d+\s+Title))',
            re.MULTILINE | re.DOTALL | re.IGNORECASE
        ),
    }
    
    def __init__(self):
        self.bill_title: Optional[str] = None
        self.bill_type: Optional[str] = None  # 'Government Bill', 'Member's Bill', etc.
    
    def parse_pdf(self, pdf_path: str) -> Tuple[List[ParsedSection], Dict[str, Any]]:
        """
        Parse a PDF file and extract structured sections.
        
        Args:
            pdf_path: Path to the PDF file
            
        Returns:
            Tuple of (list of ParsedSection, metadata dict)
        """
        try:
            import PyPDF2
        except ImportError:
            raise ImportError("PyPDF2 is required for PDF parsing. Install with: pip install PyPDF2")
        
        # Extract text from PDF
        full_text = ""
        page_texts = []
        
        with open(pdf_path, 'rb') as f:
            pdf_reader = PyPDF2.PdfReader(f)
            for i, page in enumerate(pdf_reader.pages):
                page_text = page.extract_text()
                page_texts.append((i + 1, page_text))
                full_text += page_text + "\n"
        
        return self.parse_text(full_text)
    
    def parse_text(self, text: str) -> Tuple[List[ParsedSection], Dict[str, Any]]:
        """
        Parse raw text and extract structured sections.
        
        Args:
            text: Full text content of the bill
            
        Returns:
            Tuple of (list of ParsedSection, metadata dict)
        """
        sections = []
        metadata = {}
        
        # Clean text - remove page markers
        clean_text = self.PATTERNS['page_marker'].sub('', text)
        
        # Extract bill title (usually first line or two)
        title_match = re.search(
            r'^([A-Z][^\n]+(?:\n[A-Z][^\n]+)?)\s*(?:Government|Member\'?s?|Local|Private)\s+Bill',
            clean_text,
            re.MULTILINE
        )
        if title_match:
            self.bill_title = title_match.group(1).strip()
            metadata['bill_title'] = self.bill_title
        
        # Extract bill type
        type_match = re.search(r'(Government|Member\'?s?|Local|Private)\s+Bill', clean_text, re.IGNORECASE)
        if type_match:
            self.bill_type = type_match.group(0)
            metadata['bill_type'] = self.bill_type
        
        # Extract explanatory note / general policy statement
        explanatory_sections = self._extract_explanatory(clean_text)
        sections.extend(explanatory_sections)
        
        # Extract clause by clause analysis
        analysis_sections = self._extract_clause_analysis(clean_text)
        sections.extend(analysis_sections)
        
        # Extract main body - Parts and Clauses
        body_sections = self._extract_body_sections(clean_text)
        sections.extend(body_sections)
        
        # Extract schedules
        schedule_sections = self._extract_schedules(clean_text)
        sections.extend(schedule_sections)
        
        # Add metadata
        metadata['total_sections'] = len(sections)
        metadata['section_types'] = {
            'parts': len([s for s in sections if s.section_type == 'part']),
            'clauses': len([s for s in sections if s.section_type == 'clause']),
            'schedules': len([s for s in sections if s.section_type == 'schedule']),
            'explanatory': len([s for s in sections if s.section_type == 'explanatory']),
        }
        
        logger.info(f"Parsed {len(sections)} sections: {metadata['section_types']}")
        
        return sections, metadata
    
    def _extract_explanatory(self, text: str) -> List[ParsedSection]:
        """Extract explanatory note and general policy statement."""
        sections = []
        
        # Find explanatory note section
        match = self.PATTERNS['explanatory'].search(text)
        if match:
            section_title = match.group(1).strip()
            content = match.group(2).strip()
            
            if content:
                sections.append(ParsedSection(
                    number='EN',
                    title='Explanatory Note / General Policy Statement',
                    text=content,
                    section_type='explanatory',
                    parent_section=None
                ))
        
        return sections
    
    def _extract_clause_analysis(self, text: str) -> List[ParsedSection]:
        """Extract clause by clause analysis section."""
        sections = []
        
        match = self.PATTERNS['clause_analysis'].search(text)
        if match:
            content = match.group(2).strip()
            
            # Parse individual clause analyses (e.g., "Clause 1 is the Title clause.")
            clause_matches = re.findall(
                r'Clause\s+(\d+[A-Z]?)\s+(.*?)(?=Clause\s+\d|$)',
                content,
                re.DOTALL | re.IGNORECASE
            )
            
            for clause_num, clause_text in clause_matches:
                sections.append(ParsedSection(
                    number=f'CBA-{clause_num}',
                    title=f'Clause {clause_num} Analysis',
                    text=clause_text.strip(),
                    section_type='clause_analysis',
                    parent_section=None
                ))
        
        return sections
    
    def _extract_body_sections(self, text: str) -> List[ParsedSection]:
        """Extract main body - Parts and numbered clauses."""
        sections = []
        current_part = None
        
        # Find where the enacting clause starts ("The Parliament of New Zealand enacts as follows:")
        enact_match = re.search(
            r'The\s+Parliament\s+of\s+New\s+Zealand\s+enacts\s+as\s+follows:',
            text,
            re.IGNORECASE
        )
        
        if not enact_match:
            # Fallback: look for "1 Title" pattern
            enact_match = re.search(r'\n1\s+Title\b', text)
        
        if not enact_match:
            logger.warning("Could not find enacting clause or title clause")
            return sections
        
        # Get text from enacting clause to end (or schedule)
        body_start = enact_match.start()
        schedule_match = re.search(r'\nSchedule\s*\d*\n', text[body_start:], re.IGNORECASE)
        
        if schedule_match:
            body_text = text[body_start:body_start + schedule_match.start()]
        else:
            body_text = text[body_start:]
        
        # Extract Parts
        parts = self._extract_parts(body_text)
        
        # Extract numbered clauses with their Part context
        clauses = self._extract_clauses(body_text, parts)
        
        # Add parts as sections
        for part_num, part_title, part_start, part_end in parts:
            sections.append(ParsedSection(
                number=f'Part {part_num}',
                title=part_title,
                text='',  # Part text is distributed to clauses
                section_type='part',
                parent_section=None
            ))
        
        # Add clauses
        sections.extend(clauses)
        
        return sections
    
    def _extract_parts(self, text: str) -> List[Tuple[str, str, int, int]]:
        """
        Extract Part headers and their positions.
        
        Returns list of (part_number, part_title, start_pos, end_pos)
        """
        parts = []
        
        # Pattern: "Part 1\nAmendments to Part 2" or "Part 2\nAmendments to Parts 5 and 6..."
        part_pattern = re.compile(
            r'^Part\s+(\d+)\s*\n([^\n]+)',
            re.MULTILINE | re.IGNORECASE
        )
        
        matches = list(part_pattern.finditer(text))
        
        for i, match in enumerate(matches):
            part_num = match.group(1)
            part_title = match.group(2).strip()
            start_pos = match.start()
            
            # End is start of next part or end of text
            if i + 1 < len(matches):
                end_pos = matches[i + 1].start()
            else:
                end_pos = len(text)
            
            parts.append((part_num, part_title, start_pos, end_pos))
        
        return parts
    
    def _extract_clauses(
        self, 
        text: str, 
        parts: List[Tuple[str, str, int, int]]
    ) -> List[ParsedSection]:
        """Extract numbered clauses with their parent Part."""
        sections = []
        
        # Pattern for clauses: "1 Title", "2 Commencement", "4 Section 21A amended (...)"
        clause_pattern = re.compile(
            r'^(\d+[A-Z]?)\s+([A-Z][^\n]+)',
            re.MULTILINE
        )
        
        matches = list(clause_pattern.finditer(text))
        
        for i, match in enumerate(matches):
            clause_num = match.group(1)
            clause_title = match.group(2).strip()
            start_pos = match.end()
            
            # Get clause text (until next clause or end)
            if i + 1 < len(matches):
                end_pos = matches[i + 1].start()
            else:
                end_pos = len(text)
            
            clause_text = text[start_pos:end_pos].strip()
            
            # Clean up clause text - remove excess whitespace
            clause_text = re.sub(r'\n{3,}', '\n\n', clause_text)
            
            # Determine parent Part
            parent_part = None
            for part_num, part_title, part_start, part_end in parts:
                if part_start <= match.start() < part_end:
                    parent_part = f'Part {part_num}'
                    break
            
            sections.append(ParsedSection(
                number=clause_num,
                title=clause_title,
                text=clause_text,
                section_type='clause',
                parent_section=parent_part
            ))
        
        return sections
    
    def _extract_schedules(self, text: str) -> List[ParsedSection]:
        """Extract Schedule sections."""
        sections = []
        
        # Find Schedule(s)
        schedule_pattern = re.compile(
            r'^(Schedule\s*(\d*))\s*\n(.*?)(?=\n(?:Schedule\s+\d|Wellington,|Published\s+under|$))',
            re.MULTILINE | re.DOTALL | re.IGNORECASE
        )
        
        for match in schedule_pattern.finditer(text):
            schedule_header = match.group(1).strip()
            schedule_num = match.group(2) or '1'
            content = match.group(3).strip()
            
            # Try to extract schedule title from first line
            first_line = content.split('\n')[0] if content else ''
            
            sections.append(ParsedSection(
                number=f'Schedule {schedule_num}',
                title=first_line[:100] if first_line else 'Schedule',
                text=content,
                section_type='schedule',
                parent_section=None
            ))
        
        return sections
    
    def get_bill_summary(self, sections: List[ParsedSection]) -> str:
        """
        Generate a summary of the bill structure for the system prompt.
        
        Args:
            sections: List of parsed sections
            
        Returns:
            Formatted summary string
        """
        if not sections:
            return "No bill document provided."
        
        summary_lines = []
        
        if self.bill_title:
            summary_lines.append(f"**Bill:** {self.bill_title}")
        if self.bill_type:
            summary_lines.append(f"**Type:** {self.bill_type}")
        
        summary_lines.append("")
        summary_lines.append("**Structure:**")
        
        # Group by section type
        parts = [s for s in sections if s.section_type == 'part']
        clauses = [s for s in sections if s.section_type == 'clause']
        schedules = [s for s in sections if s.section_type == 'schedule']
        explanatory = [s for s in sections if s.section_type == 'explanatory']
        
        if explanatory:
            summary_lines.append("- Explanatory Note / General Policy Statement")
        
        for part in parts:
            summary_lines.append(f"- {part.number}: {part.title}")
            part_clauses = [c for c in clauses if c.parent_section == part.number]
            for clause in part_clauses[:5]:  # Show first 5 clauses per part
                summary_lines.append(f"  - Clause {clause.number}: {clause.title[:60]}...")
            if len(part_clauses) > 5:
                summary_lines.append(f"  - ... and {len(part_clauses) - 5} more clauses")
        
        # Clauses without parts
        orphan_clauses = [c for c in clauses if c.parent_section is None]
        if orphan_clauses:
            summary_lines.append("- Main Clauses:")
            for clause in orphan_clauses[:10]:
                summary_lines.append(f"  - Clause {clause.number}: {clause.title[:60]}")
            if len(orphan_clauses) > 10:
                summary_lines.append(f"  - ... and {len(orphan_clauses) - 10} more clauses")
        
        if schedules:
            summary_lines.append("- Schedules:")
            for sched in schedules:
                summary_lines.append(f"  - {sched.number}: {sched.title[:60]}")
        
        return "\n".join(summary_lines)


def parse_nz_bill(pdf_path: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any], str]:
    """
    Convenience function to parse an NZ Bill PDF.
    
    Args:
        pdf_path: Path to PDF file
        
    Returns:
        Tuple of (sections as dicts, metadata, bill summary)
    """
    parser = NZLegislationParser()
    sections, metadata = parser.parse_pdf(pdf_path)
    summary = parser.get_bill_summary(sections)
    
    return [s.to_dict() for s in sections], metadata, summary
