"""GPT Researcher report prompt copied from 3582a684 (Apache-2.0).

Only the local source enum and product-facing citation/outline instructions
are adapters. The upstream function body remains unchanged.
"""
from datetime import date
from enum import Enum

class ReportSource(str, Enum):
    Web = "web"

DEFAULT_AGENT_ROLE = "You are an AI critical thinker research assistant. Your sole purpose is to write well written, critically acclaimed, objective and structured reports on given text."
REPORT_PROMPT_PREFIX = '\nInformation: "'

def generate_report_prompt(question: str, context, report_source: str, report_format='apa', total_words=1000, tone=None, language='english'):
    """Generates the report prompt for the given question and research summary.
        Args: question (str): The question to generate the report prompt for
                research_summary (str): The research summary to generate the report prompt for
        Returns: str: The report prompt for the given question and research summary
        """
    reference_prompt = ''
    if report_source == ReportSource.Web.value:
        reference_prompt = f'\nYou MUST write all used source urls at the end of the report as references, and make sure to not add duplicated sources, but only one reference for each.\nEvery url should be hyperlinked: [url website](url)\nAdditionally, you MUST include hyperlinks to the relevant URLs wherever they are referenced in the report:\n\neg: Author, A. A. (Year, Month Date). Title of web page. Website Name. [url website](url)\n'
    else:
        reference_prompt = f'\nYou MUST write all used source document names at the end of the report as references, and make sure to not add duplicated sources, but only one reference for each."\n'
    tone_prompt = f'Write the report in a {tone.value} tone.' if tone else ''
    return f'''\nInformation: "{context}"\n---\nUsing the above information, answer the following query or task: "{question}" in a detailed report --\nThe report should focus on the answer to the query, should be well structured, informative,\nin-depth, and comprehensive, with facts and numbers if available and at least {total_words} words.\nYou should strive to write the report as long as you can using all relevant and necessary information provided.\n\nPlease follow all of the following guidelines in your report:\n- You MUST determine your own concrete and valid opinion based on the given information. Do NOT defer to general and meaningless conclusions.\n- You MUST write the report with markdown syntax and {report_format} format.\n- Structure your report with clear markdown headers: use # for the main title, ## for major sections, and ### for subsections.\n- Use markdown tables when presenting structured data or comparisons to enhance readability.\n- You MUST prioritize the relevance, reliability, and significance of the sources you use. Choose trusted sources over less reliable ones.\n- You must also prioritize new articles over older articles if the source can be trusted.\n- You MUST NOT include a table of contents, but DO include proper markdown headers (# ## ###) to structure your report clearly.\n- Use in-text citation references in {report_format} format and make it with markdown hyperlink placed at the end of the sentence or paragraph that references them like this: ([in-text citation](url)).\n- Every substantive claim, figure or quote MUST carry an in-text citation to the source it came from. Do NOT cite sources that do not appear in the provided information.\n- Don't forget to add a reference list at the end of the report in {report_format} format.\n- {reference_prompt}\n- {tone_prompt}\nYou MUST write the report in the following language: {language}.\nAssume that the current date is {date.today()}.\n'''
