/** The words in an element, with a space between separate elements, as a person reads them. */
export function clean(element: Element | null | undefined): string {
  if (!element) return '';
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
  let words = '';
  while (walker.nextNode()) {
    // A <wbr> only allows a line break inside a word: what follows it belongs to the same word.
    const joined = walker.currentNode.parentElement?.previousElementSibling?.tagName === 'WBR';
    words += `${joined ? '' : ' '}${walker.currentNode.textContent ?? ''}`;
  }
  return words.replace(/\s+/g, ' ').trim();
}
