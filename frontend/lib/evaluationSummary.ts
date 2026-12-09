import type {
  ComparisonStatus,
  CompletenessStatus,
  EvaluationSummary,
  Experiment,
  ExperimentEvaluationResult,
  ExperimentScoreRow,
  VariantEvaluationSummary,
} from '@/lib/api'

const CANONICAL_VARIANT_ORDER = ['V1', 'V2', 'V3'] as const

const ZERO = BigInt(0)
const ONE = BigInt(1)
const TWO = BigInt(2)
const TEN = BigInt(10)
const HUNDRED = BigInt(100)
const MILLION = BigInt(1000000)
const MIN_SCORE_NUM = BigInt(1)
const MAX_SCORE_NUM = BigInt(10)

type ExactRational = {
  num: bigint
  den: bigint
}

type ValidationOutcome =
  | { kind: 'valid'; value: ExactRational }
  | { kind: 'missing' }
  | { kind: 'invalid' }

function pow10BigInt(exp: number): bigint {
  let result = ONE
  for (let i = 0; i < exp; i += 1) {
    result *= TEN
  }
  return result
}

function gcdBigInt(a: bigint, b: bigint): bigint {
  let x = a < ZERO ? -a : a
  let y = b < ZERO ? -b : b
  while (y !== ZERO) {
    const t = y
    y = x % y
    x = t
  }
  return x === ZERO ? ONE : x
}

function makeRational(num: bigint, den: bigint): ExactRational {
  if (den < ZERO) {
    num = -num
    den = -den
  }
  const g = gcdBigInt(num, den)
  return { num: num / g, den: den / g }
}

function addRational(a: ExactRational, b: ExactRational): ExactRational {
  return makeRational(a.num * b.den + b.num * a.den, a.den * b.den)
}

function divRationalByInt(a: ExactRational, count: number): ExactRational {
  return makeRational(a.num, a.den * BigInt(count))
}

function compareRational(a: ExactRational, b: ExactRational): number {
  const lhs = a.num * b.den
  const rhs = b.num * a.den
  if (lhs > rhs) return 1
  if (lhs < rhs) return -1
  return 0
}

function parseNumberToRational(value: number): ExactRational | null {
  if (!Number.isFinite(value)) return null
  const str = value.toString()
  const match = /^([+-]?\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(str)
  if (!match) return null

  const intPart = match[1]
  const fracPart = match[2] || ''
  const expPart = match[3] ? parseInt(match[3], 10) : 0

  const sign = intPart.startsWith('-') ? BigInt(-1) : ONE
  const digits = (intPart.replace(/^[+-]/, '') + fracPart) || '0'
  const rawDigits = BigInt(digits) * sign
  const scaleShift = expPart - fracPart.length

  if (scaleShift >= 0) {
    return makeRational(rawDigits * pow10BigInt(scaleShift), ONE)
  }
  return makeRational(rawDigits, pow10BigInt(-scaleShift))
}

function formatRationalTwoDecimals(value: ExactRational): string {
  const scaled = value.num * HUNDRED
  const quotient = scaled / value.den
  const remainder = scaled % value.den
  const half = value.den / TWO
  const rounded =
    remainder > half || (remainder === half && value.den % TWO === ZERO)
      ? quotient + ONE
      : quotient

  const whole = rounded / HUNDRED
  const frac = (rounded % HUNDRED).toString().padStart(2, '0')
  return `${whole.toString()}.${frac}`
}

function rationalToNumber(value: ExactRational): number {
  const scaled = Number((value.num * MILLION) / value.den)
  return scaled / 1_000_000
}

export function validateClientScore(raw: unknown): ValidationOutcome {
  if (raw === null || raw === undefined) {
    return { kind: 'missing' }
  }
  if (typeof raw === 'boolean') {
    return { kind: 'invalid' }
  }
  if (typeof raw === 'string') {
    return raw.trim() === '' ? { kind: 'missing' } : { kind: 'invalid' }
  }
  if (typeof raw !== 'number' || !Number.isFinite(raw)) {
    return { kind: 'invalid' }
  }
  const rational = parseNumberToRational(raw)
  if (!rational) {
    return { kind: 'invalid' }
  }
  if (
    rational.num < MIN_SCORE_NUM * rational.den ||
    rational.num > MAX_SCORE_NUM * rational.den
  ) {
    return { kind: 'invalid' }
  }
  return { kind: 'valid', value: rational }
}

function normalizeCriterion(value: unknown): string {
  if (typeof value !== 'string') return ''
  return value.trim().replace(/\s+/g, ' ')
}

function formatVariantList(ids: string[]): string {
  if (ids.length === 1) return ids[0]
  if (ids.length === 2) return `${ids[0]} oraz ${ids[1]}`
  return `${ids.slice(0, -1).join(', ')} oraz ${ids[ids.length - 1]}`
}

export function buildClientEvaluationSummary(
  rows: ReadonlyArray<{ criterion?: unknown; scores?: Record<string, unknown> }>,
  options?: {
    expectedVariants?: string[]
    expectedCriteria?: string[]
  },
): EvaluationSummary {
  const parsedRows = (rows || []).map((row) => ({
    criterion: normalizeCriterion(row?.criterion),
    scores:
      row && typeof row.scores === 'object' && row.scores !== null
        ? row.scores
        : ({} as Record<string, unknown>),
  }))

  const warnings: string[] = []
  let variantIds: string[] = []
  const unexpectedVariants: string[] = []

  if (options?.expectedVariants && options.expectedVariants.length > 0) {
    const seen = new Set<string>()
    for (const label of options.expectedVariants) {
      const cleaned = label.trim()
      if (cleaned && !seen.has(cleaned)) {
        seen.add(cleaned)
        variantIds.push(cleaned)
      }
    }
    const seenUnexpected = new Set<string>()
    for (const row of parsedRows) {
      for (const key of Object.keys(row.scores)) {
        const cleaned = key.trim()
        if (cleaned && !seen.has(cleaned) && !seenUnexpected.has(cleaned)) {
          seenUnexpected.add(cleaned)
          unexpectedVariants.push(cleaned)
        }
      }
    }
    if (unexpectedVariants.length > 0) {
      warnings.push(
        `Wykryto oceny dla niezdefiniowanych wariantów: ${unexpectedVariants.join(', ')}.`,
      )
    }
  } else {
    const discovered = new Set<string>()
    const discoveryOrder: string[] = []
    for (const row of parsedRows) {
      for (const key of Object.keys(row.scores)) {
        const cleaned = key.trim()
        if (cleaned && !discovered.has(cleaned)) {
          discovered.add(cleaned)
          discoveryOrder.push(cleaned)
        }
      }
    }
    variantIds = CANONICAL_VARIANT_ORDER.filter((v) => discovered.has(v))
    for (const label of discoveryOrder) {
      if (!variantIds.includes(label)) {
        variantIds.push(label)
      }
    }
  }

  const normalizedExpectedCriteria: string[] = []
  const seenExpectedCriteria = new Set<string>()
  if (options?.expectedCriteria) {
    for (const item of options.expectedCriteria) {
      const norm = normalizeCriterion(item)
      if (norm && !seenExpectedCriteria.has(norm)) {
        seenExpectedCriteria.add(norm)
        normalizedExpectedCriteria.push(norm)
      }
    }
  }

  const rowCriteriaNames: string[] = []
  const seenRowCriteria = new Set<string>()
  const duplicateCriteria: string[] = []
  let emptyCriterionRows = 0

  for (const row of parsedRows) {
    if (!row.criterion) {
      emptyCriterionRows += 1
      continue
    }
    if (seenRowCriteria.has(row.criterion)) {
      if (!duplicateCriteria.includes(row.criterion)) {
        duplicateCriteria.push(row.criterion)
      }
    } else {
      seenRowCriteria.add(row.criterion)
      rowCriteriaNames.push(row.criterion)
    }
  }

  if (duplicateCriteria.length > 0) {
    warnings.push(
      `Wykryto zduplikowane kryteria w wynikach ewaluacji: ${duplicateCriteria.join(', ')}.`,
    )
  }
  if (emptyCriterionRows > 0) {
    warnings.push(`Wykryto wiersze ewaluacji bez nazwy kryterium (${emptyCriterionRows}).`)
  }

  let criteriaMismatch = false
  if (normalizedExpectedCriteria.length > 0 && parsedRows.length > 0) {
    const sameSize = seenRowCriteria.size === seenExpectedCriteria.size
    const allMatch =
      sameSize && [...seenExpectedCriteria].every((criterion) => seenRowCriteria.has(criterion))
    if (!allMatch) {
      criteriaMismatch = true
      warnings.push('Zestaw ocenionych kryteriów różni się od zdefiniowanego w eksperymencie.')
    }
  }

  const totalCriteria =
    normalizedExpectedCriteria.length > 0
      ? new Set([...normalizedExpectedCriteria, ...rowCriteriaNames]).size
      : rowCriteriaNames.length

  const validSums: Record<string, ExactRational> = {}
  const validCounts: Record<string, number> = {}
  const missingCounts: Record<string, number> = {}
  const invalidCounts: Record<string, number> = {}
  const evaluatedCriteriaByVariant: Record<string, string[]> = {}

  for (const vid of variantIds) {
    validSums[vid] = makeRational(ZERO, ONE)
    validCounts[vid] = 0
    missingCounts[vid] = 0
    invalidCounts[vid] = 0
    evaluatedCriteriaByVariant[vid] = []
  }

  parsedRows.forEach((row, idx) => {
    const criterionLabel = row.criterion || `Kryterium #${idx + 1}`
    for (const vid of variantIds) {
      if (!Object.prototype.hasOwnProperty.call(row.scores, vid)) {
        missingCounts[vid] += 1
        continue
      }
      const validation = validateClientScore(row.scores[vid])
      if (validation.kind === 'valid') {
        validSums[vid] = addRational(validSums[vid], validation.value)
        validCounts[vid] += 1
        evaluatedCriteriaByVariant[vid].push(criterionLabel)
      } else if (validation.kind === 'missing') {
        missingCounts[vid] += 1
      } else {
        invalidCounts[vid] += 1
      }
    }
  })

  if (normalizedExpectedCriteria.length > 0 && parsedRows.length > 0) {
    const missingCriteriaCount = normalizedExpectedCriteria.filter(
      (c) => !seenRowCriteria.has(c),
    ).length
    if (missingCriteriaCount > 0) {
      for (const vid of variantIds) {
        missingCounts[vid] += missingCriteriaCount
      }
    }
  }

  const exactMeans: Record<string, ExactRational | null> = {}
  const floatMeans: Record<string, number | null> = {}
  const displayMeans: Record<string, string | null> = {}
  const completenessByVariant: Record<string, CompletenessStatus> = {}

  for (const vid of variantIds) {
    const count = validCounts[vid]
    if (count === 0) {
      exactMeans[vid] = null
      floatMeans[vid] = null
      displayMeans[vid] = null
      completenessByVariant[vid] = 'empty'
    } else {
      const mean = divRationalByInt(validSums[vid], count)
      exactMeans[vid] = mean
      floatMeans[vid] = rationalToNumber(mean)
      displayMeans[vid] = formatRationalTwoDecimals(mean)
      completenessByVariant[vid] =
        totalCriteria > 0 &&
        count === totalCriteria &&
        invalidCounts[vid] === 0 &&
        missingCounts[vid] === 0
          ? 'complete'
          : 'partial'
    }
  }

  const evaluatedVariants = variantIds.filter((vid) => validCounts[vid] > 0)
  const hasInvalidData =
    variantIds.some((vid) => invalidCounts[vid] > 0) ||
    unexpectedVariants.length > 0 ||
    duplicateCriteria.length > 0 ||
    emptyCriterionRows > 0
  const hasIncompleteData = variantIds.some((vid) => completenessByVariant[vid] !== 'complete')

  if (variantIds.some((vid) => invalidCounts[vid] > 0)) {
    const details = variantIds
      .filter((vid) => invalidCounts[vid] > 0)
      .map((vid) => `${vid} (${invalidCounts[vid]})`)
      .join(', ')
    warnings.push(`Wykryto nieprawidłowe wartości ocen (wykluczone ze średniej): ${details}.`)
  }

  let bestVariants: string[] = []
  let bestScore: number | null = null
  let bestDisplayScore: string | null = null
  const ranks: Record<string, number | null> = Object.fromEntries(
    variantIds.map((vid) => [vid, null]),
  )
  let isComparable = false
  let comparisonStatus: ComparisonStatus
  let message: string

  if (parsedRows.length === 0 || evaluatedVariants.length === 0) {
    comparisonStatus = 'no_data'
    message = 'Brak wystarczających danych do obliczenia średniej i wskazania najlepszego wariantu.'
  } else if (evaluatedVariants.length === 1) {
    const onlyVid = evaluatedVariants[0]
    comparisonStatus = 'single_variant_only'
    message =
      variantIds.length <= 1
        ? `Oceniono tylko jeden wariant (${onlyVid}, średnia ${displayMeans[onlyVid]} / 10). Porównanie wymaga co najmniej dwóch wariantów.`
        : `Tylko wariant ${onlyVid} posiada poprawne oceny (średnia ${displayMeans[onlyVid]} / 10) — pozostałe warianty nie mają ocen, więc nie można rozstrzygnąć porównania.`
  } else {
    const distinctCounts = new Set(evaluatedVariants.map((vid) => validCounts[vid]))
    const distinctCriteriaSets = new Set(
      evaluatedVariants.map((vid) => [...evaluatedCriteriaByVariant[vid]].sort().join('\u0000')),
    )
    const unequalCompleteness = distinctCounts.size > 1
    const differentCriteriaSubsets = distinctCriteriaSets.size > 1

    if (unequalCompleteness) {
      const countsDesc = evaluatedVariants
        .map((vid) => `${vid}: ${validCounts[vid]}/${totalCriteria}`)
        .join(', ')
      warnings.push(`Warianty mają różną liczbę poprawnych ocen (${countsDesc}).`)
    }
    if (differentCriteriaSubsets && !unequalCompleteness) {
      warnings.push('Oceniane warianty były punktowane według różnych podzbiorów kryteriów.')
    }

    if (
      hasInvalidData ||
      criteriaMismatch ||
      unequalCompleteness ||
      differentCriteriaSubsets
    ) {
      comparisonStatus = 'incomparable'
      isComparable = false
      const reasons: string[] = []
      if (unequalCompleteness) {
        reasons.push('warianty mają różny poziom kompletności ocen')
      }
      if (differentCriteriaSubsets || criteriaMismatch) {
        reasons.push('warianty nie były oceniane według identycznego zestawu kryteriów')
      }
      if (hasInvalidData) {
        reasons.push('w danych wykryto nieprawidłowe wartości')
      }
      message = `Wyniki nie są w pełni porównywalne (${reasons.join('; ')}), dlatego nie wskazano rozstrzygającego zwycięzcy.`
    } else {
      isComparable = true
      const sortable = evaluatedVariants
        .map((vid) => ({ vid, score: exactMeans[vid]! }))
        .sort((a, b) => compareRational(b.score, a.score))

      const topExact = sortable[0].score
      bestVariants = evaluatedVariants.filter(
        (vid) => compareRational(exactMeans[vid]!, topExact) === 0,
      )
      bestScore = rationalToNumber(topExact)
      bestDisplayScore = formatRationalTwoDecimals(topExact)

      let prevScore: ExactRational | null = null
      let currentRank = 0
      sortable.forEach((entry, idx) => {
        if (prevScore === null || compareRational(entry.score, prevScore) !== 0) {
          currentRank = idx + 1
          prevScore = entry.score
        }
        ranks[entry.vid] = currentRank
      })

      const partialSuffix =
        validCounts[bestVariants[0]] < totalCriteria
          ? ` (na podstawie częściowej ewaluacji: ${validCounts[bestVariants[0]]}/${totalCriteria} kryteriów)`
          : ''

      if (bestVariants.length > 1) {
        comparisonStatus = 'tie'
        message =
          bestVariants.length === evaluatedVariants.length
            ? `Remis wszystkich ocenianych wariantów (${formatVariantList(bestVariants)}) ze średnią oceną ${bestDisplayScore} / 10${partialSuffix}.`
            : `Remis (ex aequo): warianty ${formatVariantList(bestVariants)} uzyskały najwyższą średnią ocenę ${bestDisplayScore} / 10${partialSuffix}.`
      } else {
        comparisonStatus = 'winner'
        message = `Najlepszy wariant: ${bestVariants[0]} ze średnią oceną ${bestDisplayScore} / 10${partialSuffix}.`
      }
    }
  }

  const variants: VariantEvaluationSummary[] = variantIds.map((vid) => {
    const cStatus = completenessByVariant[vid]
    const vCount = validCounts[vid]
    const mCount = missingCounts[vid]
    const invCount = invalidCounts[vid]

    let statusNote: string
    if (cStatus === 'empty') {
      statusNote = 'Brak wystarczających danych do obliczenia średniej.'
    } else if (cStatus === 'partial') {
      const parts = [`Uwzględniono ${vCount} z ${totalCriteria} kryteriów`]
      if (mCount > 0) parts.push(`brak ocen: ${mCount}`)
      if (invCount > 0) parts.push(`wykluczone nieprawidłowe wartości: ${invCount}`)
      statusNote = `Ewaluacja niekompletna (${parts.join(', ')}).`
    } else {
      statusNote = `Ewaluacja kompletna (${vCount}/${totalCriteria} kryteriów).`
    }

    return {
      variant_id: vid,
      valid_count: vCount,
      total_criteria: totalCriteria,
      missing_count: mCount,
      invalid_count: invCount,
      mean_score: floatMeans[vid],
      display_score: displayMeans[vid],
      completeness: cStatus,
      is_best: bestVariants.includes(vid),
      rank: ranks[vid],
      evaluated_criteria: evaluatedCriteriaByVariant[vid],
      status_note: statusNote,
    }
  })

  return {
    scale_min: 1,
    scale_max: 10,
    higher_is_better: true,
    uses_weights: false,
    total_criteria: totalCriteria,
    evaluated_criteria_count: rowCriteriaNames.length,
    comparison_status: comparisonStatus,
    is_comparable: isComparable,
    has_incomplete_data: hasIncompleteData,
    has_invalid_data: hasInvalidData,
    best_variants: bestVariants,
    best_score: bestScore,
    best_display_score: bestDisplayScore,
    message,
    variants,
    warnings,
  }
}

export function resolveExperimentEvaluation(
  experiment: Experiment,
): ExperimentEvaluationResult | null {
  if (experiment.evaluation && Array.isArray(experiment.evaluation.rows)) {
    return experiment.evaluation
  }
  if (!experiment.evaluation_json) {
    return null
  }
  try {
    const parsed = JSON.parse(experiment.evaluation_json) as {
      rows?: ExperimentScoreRow[]
      summary?: EvaluationSummary
      disclaimer?: string
    }
    if (!parsed || !Array.isArray(parsed.rows)) {
      return null
    }
    const expectedVariants = experiment.versions.map((v) => v.label)
    const summary =
      parsed.summary ??
      buildClientEvaluationSummary(parsed.rows, {
        expectedVariants,
        expectedCriteria: experiment.criteria,
      })
    return {
      rows: parsed.rows,
      summary,
      disclaimer:
        parsed.disclaimer ||
        'Oceny są szacunkami modelu AI i mogą się różnić między uruchomieniami. Nie stanowią dowodu statystycznej przewagi.',
    }
  } catch {
    return null
  }
}