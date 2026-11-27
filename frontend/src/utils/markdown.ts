import DOMPurify from 'dompurify'

// GPT Researcher 3582a684, frontend/nextjs/helpers/markdownHelper.ts:
// sanitize the final HTML after markdown conversion and preview decoration.
export function sanitizeMarkdownHtml(html: string): string {
  return DOMPurify.sanitize(html, { ADD_ATTR: ['target'] })
}
