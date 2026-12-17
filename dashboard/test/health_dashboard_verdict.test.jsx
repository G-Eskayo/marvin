import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import { OverallBadge } from '../src/components/HealthDashboard.jsx'

describe('OverallBadge', () => {
  it('shows "No health data yet" when overall is grey', () => {
    render(<OverallBadge overall='grey' generatedAt={null} refreshing={false} onRefresh={() => {}} copy={null} />)
    expect(screen.getByText('No health data yet')).toBeInTheDocument()
  })

  it('shows "Something is broken" when overall is red', () => {
    render(<OverallBadge overall='red' generatedAt={null} refreshing={false} onRefresh={() => {}} copy={null} />)
    expect(screen.getByText('Something is broken')).toBeInTheDocument()
  })

  it('shows "Degraded" when overall is yellow', () => {
    render(<OverallBadge overall='yellow' generatedAt={null} refreshing={false} onRefresh={() => {}} copy={null} />)
    expect(screen.getByText('Degraded')).toBeInTheDocument()
  })

  it('shows "All checks healthy" when overall is green', () => {
    render(<OverallBadge overall='green' generatedAt={null} refreshing={false} onRefresh={() => {}} copy={null} />)
    expect(screen.getByText('All checks healthy')).toBeInTheDocument()
  })

  it('displays source line copy when provided', () => {
    const copy = 'From Desktop Mac, as of 5 min ago'
    render(<OverallBadge overall='green' generatedAt={null} refreshing={false} onRefresh={() => {}} copy={copy} />)
    expect(screen.getByText(copy)).toBeInTheDocument()
  })

  it('formats generated_at as a timestamp', () => {
    const generatedAt = '2026-11-10T12:00:00Z'
    render(<OverallBadge overall='green' generatedAt={generatedAt} refreshing={false} onRefresh={() => {}} copy={null} />)
    const formatted = new Date(generatedAt).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
    expect(screen.getByText(new RegExp(`last run: ${formatted.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`))).toBeInTheDocument()
  })

  it('shows never when generatedAt is null', () => {
    render(<OverallBadge overall='green' generatedAt={null} refreshing={false} onRefresh={() => {}} copy={null} />)
    expect(screen.getByText(/last run: never/)).toBeInTheDocument()
  })

  it('displays refresh button with correct disabled state', () => {
    const { rerender } = render(<OverallBadge overall='green' generatedAt={null} refreshing={false} onRefresh={() => {}} copy={null} />)
    expect(screen.getByRole('button', { name: /Refresh now/ })).not.toBeDisabled()

    rerender(<OverallBadge overall='green' generatedAt={null} refreshing={true} onRefresh={() => {}} copy={null} />)
    expect(screen.getByRole('button', { name: /Refreshing/ })).toBeDisabled()
  })

  it('renders grey badge with correct color classes when overall is grey', () => {
    render(<OverallBadge overall='grey' generatedAt={null} refreshing={false} onRefresh={() => {}} copy={null} />)
    const badge = screen.getByText('No health data yet').closest('span')
    expect(badge.className).toContain('bg-neutral-500')
    expect(badge.className).toContain('border-neutral-700')
  })

  it('severity is checked before no-data override', () => {
    // Red should show red text even though data might be stale
    render(<OverallBadge overall='red' generatedAt={null} refreshing={false} onRefresh={() => {}} copy={null} />)
    const badge = screen.getByText('Something is broken').closest('span')
    expect(badge.className).toContain('text-red-300')
  })
})
