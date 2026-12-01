const RESULTS_PER_PAGE = 60

export function paginateResults<T>(results: readonly T[], page: number) {
  const start = page * RESULTS_PER_PAGE
  return {
    resultCount: results.length,
    totalPages: Math.ceil(results.length / RESULTS_PER_PAGE),
    visibleResults: results.slice(start, start + RESULTS_PER_PAGE),
  }
}
