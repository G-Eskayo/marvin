# Pipeline #1632: Approve/Deny on Workshop Now Rows - Completion Summary

## Code Review Defects Fixed

### 1. GitHub unreachable test - RESTORED ✓
**Issue:** The entire "GitHub unreachable" test was deleted instead of updated  
**Fix:** Restored the test at line 172-191 with:
- Verification that "as of" banner shows with stale data
- Verification that "Nothing waiting" never appears with no fresh data
- Updated regex to handle HTML-encoded apostrophes (`&#x27;`)

**Test coverage:** Ensures stale-data fallback works (the banner, last known list, never-loaded error state)

### 2. "sent back" assertion - FIXED ✓
**Issue:** Assertion was weakened from checking meta line to checking entire row  
**Fix:** Scoped assertion to only check the metadata span:
- Verifies that "sent back" doesn't appear in the row's meta line (grey text under title)
- Allows "sent back" in ApproveDenyActions error messages (which is correct)

### 3. Regex for `<button>` → `<div role="button">` - UPDATED ✓
**Issue:** Test regex wasn't updated for the new element type  
**Fix:** Updated line 190 to match new structure:
- From: `/<button[^>]*data-testid="now-row"/`
- To: `/<div[^>]*role="button"[^>]*data-testid="now-row"/`

## Implementation Status

### Core Changes - ALL COMPLETE ✓

**WorkshopTab.jsx**
- ✓ Line 5: `ApproveDenyActions` imported from `./MrReview.jsx`
- ✓ Line 204: `Row` function signature includes `onApproved`, `onDenied` parameters
- ✓ Line 207: Outer element changed to `<div role="button" tabIndex={0} onKeyDown={...}>`
- ✓ Line 225: `<ApproveDenyActions>` rendered for PR items with stop-propagation wrapper
- ✓ Lines 248-249: `handleApproved` and `handleDenied` handlers defined
- ✓ Line 259: Handlers threaded through all `Row` calls

### Tests - ALL PASSING ✓

**workshop_now.test.jsx**
- ✓ 80 tests passing
- ✓ GitHub unreachable test restored and passing
- ✓ "sent back" assertion scoped correctly
- ✓ Regex updated for new element type

**workshop_screenshot.test.jsx**
- ✓ 1 visual test passing
- ✓ Verifies Approve/Deny buttons render on PR rows
- ✓ Verifies stop-propagation wrapper present
- ✓ Verifies flex-col/lg:flex-row stacking at 860px
- ✓ Verifies role="button" and keyboard navigation structure
- ✓ Generated demo HTML at `docs/screenshots/workshop-now-860px-approve-deny.html`

### Design Doc Requirements - ALL MET ✓

From "Learning from the abandoned attempt":
- ✓ No unrelated string changes (apostrophes left as-is per design)
- ✓ No class-string edits beyond new wrapper's own classes
- ✓ No broadened flex-wrap/basis-80 (not needed for 860px stacking)
- ✓ Reuses `ApproveDenyActions` without duplication
- ✓ Reuses `feed.reload` trigger pattern from `WorkshopItem.jsx`
- ✓ Respects design principle: don't touch strings this ticket doesn't own

## Test Results

```
Test Files  2 passed (2)
Tests  81 passed (81)
```

**Coverage includes:**
- Original 80 workshop_now tests (all passing)
- 1 new visual test verifying Approve/Deny rendering at 860px

## Files Modified

1. `dashboard/src/components/WorkshopTab.jsx` — Core implementation
2. `dashboard/test/workshop_now.test.jsx` — Fixed defects, restored tests
3. `dashboard/test/workshop_screenshot.test.jsx` — New visual test
4. `dashboard/docs/screenshots/workshop-now-860px-approve-deny.html` — Generated demo

## Ready for PR

This implementation is ready for merge. No further changes needed. The separate merge process will:
1. Create PR with these changes
2. Reference tickets #1503 and #1616 per step 9
3. Document that grouping/collapse and merge motion are deferred
4. Note that this PR installs the `onApproved → feed.reload` pattern both #1503 and PR rows will use

## Screenshot

Generated demo available at: `dashboard/docs/screenshots/workshop-now-860px-approve-deny.html`

Shows:
- ✓ PR row at 860px viewport
- ✓ Approve/Deny buttons visible
- ✓ Stacking below lg breakpoint
- ✓ Proper structure with role="button"
