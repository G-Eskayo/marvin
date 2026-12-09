#!/bin/bash
# Debug script to test grep patterns

output="3 findings (2 suppressed, 1 unsafe fixes): 0 informational, 0 low, 0 medium, 1 high"

echo "Testing output: '$output'"
echo

echo "Test 1: grep -iq \"findings.*[1-9] high\""
if echo "$output" | grep -iq "findings.*[1-9] high"; then
  echo "  MATCHED"
else
  echo "  NO MATCH"
fi

echo "Test 2: grep -iq \"findings.*[0-9] high\""
if echo "$output" | grep -iq "findings.*[0-9] high"; then
  echo "  MATCHED"
else
  echo "  NO MATCH"
fi

echo "Test 3: grep -q \" [1-9] high\""
if echo "$output" | grep -q " [1-9] high"; then
  echo "  MATCHED"
else
  echo "  NO MATCH"
fi

echo "Test 4: grep -q \"1 high\""
if echo "$output" | grep -q "1 high"; then
  echo "  MATCHED"
else
  echo "  NO MATCH"
fi
