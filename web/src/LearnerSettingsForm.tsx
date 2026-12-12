import { useEffect, useState } from 'react'
import {
  DIALECT_LABELS,
  LEVELS,
  getSettings,
  saveSettings,
  type Dialect,
  type LearnerSettings,
} from './api'

/** Level and dialect for new conversations. Saved as soon as either changes. */
export default function LearnerSettingsForm() {
  const [settings, setSettings] = useState<LearnerSettings | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    getSettings()
      .then(setSettings)
      .catch(() => setError('Could not load your settings.'))
  }, [])

  async function change(next: LearnerSettings) {
    const previous = settings
    setSettings(next)
    setError(null)
    try {
      setSettings(await saveSettings(next))
    } catch {
      setSettings(previous)
      setError('Could not save your settings.')
    }
  }

  if (!settings) return error ? <p role="alert">{error}</p> : null

  return (
    <section className="settings" aria-label="Settings">
      <fieldset>
        <legend>Your level</legend>
        <div className="segmented">
          {LEVELS.map((level) => (
            <label key={level} className={settings.level === level ? 'selected' : undefined}>
              <input
                type="radio"
                name="level"
                value={level}
                checked={settings.level === level}
                onChange={() => change({ ...settings, level })}
              />
              {level}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="settings-dialect">
        <label htmlFor="dialect">Spanish from</label>
        <select
          id="dialect"
          value={settings.dialect}
          onChange={(e) => change({ ...settings, dialect: e.target.value as Dialect })}
        >
          {Object.entries(DIALECT_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </div>
      <p className="settings-note">Applies to new conversations.</p>
      {error && <p role="alert">{error}</p>}
    </section>
  )
}
