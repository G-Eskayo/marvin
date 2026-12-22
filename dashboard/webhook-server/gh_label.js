// Label a GitHub issue, creating the label if it doesn't exist. Tolerates label-already-exists errors.
export async function addLabelOrCreate(exec, targetArgs, label) {
  try {
    // Try to add the label directly: exec('gh', ['issue', 'edit', '#', '--repo', 'org/repo', '--add-label', 'label-name'])
    return await exec('gh', [...targetArgs, '--add-label', label])
  } catch (error) {
    // If the label doesn't exist ("not found"), create it, then retry
    if (String(error.message).toLowerCase().includes('not found')) {
      // Extract repo from targetArgs (it's the value after '--repo')
      const repoIdx = targetArgs.indexOf('--repo')
      if (repoIdx === -1 || repoIdx + 1 >= targetArgs.length) throw error
      const repo = targetArgs[repoIdx + 1]

      // Create the label (tolerate "already exists" error)
      try {
        await exec('gh', ['label', 'create', label, '--repo', repo])
      } catch (createError) {
        // If the label already exists, that's fine; re-throw anything else
        if (!String(createError.message).toLowerCase().includes('already exists')) throw createError
      }

      // Retry the add-label call
      return await exec('gh', [...targetArgs, '--add-label', label])
    }
    throw error
  }
}
