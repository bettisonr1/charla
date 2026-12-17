export type Role = 'user' | 'assistant'

export type ErrorCategory =
  | 'grammar'
  | 'verb_tense'
  | 'gender_agreement'
  | 'vocabulary'
  | 'preposition'
  | 'ser_estar'
  | 'subjunctive'
  | 'word_order'
  | 'register'
  | 'spelling'

/** A correction placed in the learner's message. Offsets are code points, end exclusive. */
export interface Correction {
  original: string
  corrected: string
  category: ErrorCategory
  explanation: string
  start: number
  end: number
}

export type InputMode = 'text' | 'voice'

export interface Message {
  id: string
  role: Role
  content: string
  /** 'voice': the content is a speech-to-text transcript of what the learner said. */
  input_mode?: InputMode
  /** undefined/null: not checked (yet) or the check failed. []: checked and clean. */
  corrections?: Correction[] | null
  created_at: string
}

export type Level = 'A2' | 'B1' | 'B2'
export type Dialect = 'neutral' | 'spain' | 'mexico' | 'argentina'

export const LEVELS: Level[] = ['A2', 'B1', 'B2']

export const DIALECT_LABELS: Record<Dialect, string> = {
  neutral: 'Neutral',
  spain: 'Spain',
  mexico: 'Mexico',
  argentina: 'Argentina',
}

export interface LearnerSettings {
  level: Level
  dialect: Dialect
}

export interface Conversation {
  id: string
  scenario: string
  level: Level
  dialect: Dialect
  created_at: string
  ended_at?: string | null
}

export interface ConversationDetail extends Conversation {
  messages: Message[]
}

/** Events the server sends over the chat WebSocket. */
export type ServerEvent =
  | { type: 'user_message_saved'; id: string }
  | { type: 'corrections'; message_id: string; corrections: Correction[] }
  | { type: 'token'; text: string }
  | { type: 'message_done'; id: string; content: string }
  | { type: 'error'; detail: string }
  /** One spoken sentence of the reply, in order. May arrive after message_done. */
  | { type: 'audio'; seq: number; mime: string; data: string }
  | { type: 'audio_done' }
  | { type: 'audio_unavailable' }

/** Close code the server uses when the conversation does not exist. */
export const CLOSE_NOT_FOUND = 4404

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, init)
  if (!response.ok) throw new Error(`${response.status} ${response.statusText}`)
  return (await response.json()) as T
}

export function createConversation(scenario: string): Promise<Conversation> {
  return request('/conversations', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scenario }),
  })
}

export function getSettings(): Promise<LearnerSettings> {
  return request('/settings')
}

export function saveSettings(settings: LearnerSettings): Promise<LearnerSettings> {
  return request('/settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(settings),
  })
}

export function listConversations(): Promise<Conversation[]> {
  return request('/conversations')
}

export function getConversation(id: string): Promise<ConversationDetail> {
  return request(`/conversations/${id}`)
}

export function endConversation(id: string): Promise<Conversation> {
  return request(`/conversations/${id}/end`, { method: 'POST' })
}

export interface SummaryExample {
  sentence: string
  original: string
  corrected: string
  corrected_sentence: string
  explanation: string
}

export interface SummaryGroup {
  category: ErrorCategory
  count: number
  examples: SummaryExample[]
}

/** How a pattern the conversation quietly steered towards went (learner memory). */
export interface PracticeLine {
  pattern_id: string
  label: string
  correct_uses: number
  hits: number
}

export interface ConversationSummary {
  conversation_id: string
  ended_at: string | null
  messages_sent: number
  total_corrections: number
  groups: SummaryGroup[]
  practice?: PracticeLine[]
  /** True until the memory sweep has looked at this conversation; fetch again shortly. */
  practice_pending?: boolean
}

export function getSummary(id: string): Promise<ConversationSummary> {
  return request(`/conversations/${id}/summary`)
}

export type Direction = 'up' | 'down' | 'flat'

export interface DashboardHeadline {
  this_week_rate: number | null
  last_week_rate: number | null
  change_pct: number | null
  words_this_week: number
}

export interface CategoryTrend {
  category: ErrorCategory
  total: number
  this_week_rate: number | null
  /** Oldest first, null for a week with no checked words. null overall: too little data. */
  weekly_rates: (number | null)[] | null
  direction: Direction | null
  examples: SummaryExample[]
}

export interface RecurringMistake {
  original: string
  corrected: string
  category: ErrorCategory
  count: number
  example_sentence: string
}

export interface WeekStats {
  week_start: string
  conversations: number
  messages_sent: number
  corrections: number
  words: number
}

export interface RecentConversation {
  id: string
  scenario: string
  created_at: string
  ended_at: string | null
  messages_sent: number
  corrections: number
}

export interface Dashboard {
  generated_at: string
  window_weeks: number
  headline: DashboardHeadline
  categories: CategoryTrend[]
  recurring: RecurringMistake[]
  weeks: WeekStats[]
  recent: RecentConversation[]
}

export function getDashboard(): Promise<Dashboard> {
  return request('/dashboard')
}

export type PatternStatus = 'active' | 'mastered' | 'dismissed'
export type PatternStage = 'working_on' | 'getting_there' | 'fixed' | 'dismissed'

/** A recurring mistake, as a rule, built up across conversations (learner memory). */
export interface MistakePattern {
  id: string
  label: string
  rule: string
  category: ErrorCategory
  status: PatternStatus
  status_source: 'rule' | 'learner'
  stage: PatternStage
  hits: number
  last_hit_at: string | null
  correct_uses: number
  correct_uses_since_last_hit: number
  examples: SummaryExample[]
}

export function listPatterns(): Promise<MistakePattern[]> {
  return request('/memory/patterns')
}

export function setPatternStatus(id: string, status: PatternStatus): Promise<MistakePattern> {
  return request(`/memory/patterns/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ status }),
  })
}

/** Human-readable names for error categories. */
export const CATEGORY_LABELS: Record<ErrorCategory, string> = {
  grammar: 'Grammar',
  verb_tense: 'Verb tense',
  gender_agreement: 'Gender agreement',
  vocabulary: 'Vocabulary',
  preposition: 'Prepositions',
  ser_estar: 'Ser / estar',
  subjunctive: 'Subjunctive',
  word_order: 'Word order',
  register: 'Register',
  spelling: 'Spelling',
}

export function chatSocketUrl(id: string, speech = false): string {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  const query = speech ? '?speech=1' : ''
  return `${scheme}://${window.location.host}/api/conversations/${id}/ws${query}`
}

/** Turn a recorded clip into text. Throws with a message fit to show the learner. */
export async function transcribe(audio: Blob): Promise<string> {
  const body = new FormData()
  body.append('audio', audio, 'clip')
  let response: Response
  try {
    response = await fetch('/api/voice/transcribe', { method: 'POST', body })
  } catch {
    throw new Error("Couldn't reach the server. Try again or type instead.")
  }
  if (!response.ok) {
    if (response.status === 422) throw new Error("Didn't catch that. Try again.")
    if (response.status === 413) throw new Error('That was too long. Try a shorter message.')
    let detail = 'Speech recognition failed. Try again or type instead.'
    try {
      const json = (await response.json()) as { detail?: string }
      if (json.detail) detail = json.detail
    } catch {
      // keep the generic message
    }
    throw new Error(detail)
  }
  return ((await response.json()) as { text: string }).text
}
