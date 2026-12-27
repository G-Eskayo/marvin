// Stack of modal names to handle nested/overlapping modals. Only clear keyboard shortcuts
// when the entire stack is empty.
const modalStack = new Set()

export function markModalOpen(modalName = 'default') {
  if (modalName) {
    modalStack.add(String(modalName))
  }
}

export function markModalClosed(modalName = 'default') {
  modalStack.delete(String(modalName))
}

export function isModalOpen() {
  return modalStack.size > 0
}
