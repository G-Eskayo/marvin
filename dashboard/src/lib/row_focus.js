// Shared jump-and-flash effect: scroll to a row by its data attribute and animate a highlight.
// Used by multiple drill-down views to focus on a row when returning from a detail view.

export function focusRow(attributeName, attributeValue, highlightColor) {
  const selector = `[${CSS.escape(attributeName)}="${CSS.escape(attributeValue)}"]`
  const card = document.querySelector(selector)
  if (card) {
    card.scrollIntoView({ block: 'center', behavior: 'smooth' })
    // Calculate a boxShadow based on the highlight color
    const shadow = `0 0 0 2px ${highlightColor}, 0 0 22px ${highlightColor}99`
    card.animate(
      [
        { boxShadow: shadow },
        { boxShadow: shadow, offset: 0.35 },
        { boxShadow: '0 0 0 0 transparent' }
      ],
      { duration: 1600, easing: 'ease-out' }
    )
  }
}
