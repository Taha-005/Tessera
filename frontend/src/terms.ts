/** Banner term codes: the second calendar year + 10 (Fall) / 20 (Spring), e.g. Fall 2027-28 -> 202810. */
export type Season = 'fall' | 'spring'

export function academicYear(startYear: number): string {
  return `${startYear}-${String((startYear + 1) % 100).padStart(2, '0')}`
}

export function bannerCode(season: Season, startYear: number): string {
  return `${startYear + 1}${season === 'fall' ? '10' : '20'}`
}
