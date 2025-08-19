import { create } from 'zustand'

export const useAuth = create((set) => {
  // hydrate from localStorage
  let initial = { token: null, role: null, username: null }
  try {
    const saved = JSON.parse(localStorage.getItem('auth') || 'null')
    if (saved && typeof saved === 'object') initial = saved
  } catch {}
  return {
    ...initial,
    setAuth: (token, role, username) => {
      const next = { token, role, username }
      try { localStorage.setItem('auth', JSON.stringify(next)) } catch {}
      set(next)
    },
    logout: () => {
      try { localStorage.removeItem('auth') } catch {}
      set({ token: null, role: null, username: null })
    },
  }
})

export const useExam = create((set) => ({
  startedAt: null,
  durationSec: 15 * 60, // 15 min default
  attemptId: null,
  examMeta: null,
  answers: {}, // { [questionId]: text }
  setDuration: (sec) => set({ durationSec: sec }),
  start: (attemptId=null, durationSec=null, examMeta=null) => set({ startedAt: Date.now(), attemptId, durationSec: durationSec ?? (15*60), examMeta }),
  setAnswer: (qid, text) => set((s) => ({ answers: { ...s.answers, [qid]: text } })),
  reset: () => set({ startedAt: null, attemptId: null, examMeta: null, answers: {} }),
}))
