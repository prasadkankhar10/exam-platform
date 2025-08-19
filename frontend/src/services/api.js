import axios from 'axios'

// Detect backend base URL from current host and protocol (assumes backend on :8000)
const host = window.location.hostname
const proto = window.location.protocol // 'http:' or 'https:'
const isDev = window.location.port === '5173'
export const API_BASE = isDev ? '/api' : `${proto}//${host}:8000`

export const api = axios.create({
  baseURL: API_BASE,
})

// Bootstrap Authorization from localStorage if available
try {
  const saved = JSON.parse(localStorage.getItem('auth') || 'null')
  if (saved?.token) {
    api.defaults.headers.common['Authorization'] = `Bearer ${saved.token}`
  }
} catch {}

export function setAuth(token) {
  api.defaults.headers.common['Authorization'] = `Bearer ${token}`
}

export async function login(username, password) {
  const params = new URLSearchParams()
  params.append('username', username)
  params.append('password', password)
  const { data } = await api.post('/auth/token', params)
  setAuth(data.access_token)
  return data
}

export async function signup(username, password) {
  const { data } = await api.post('/auth/signup', { username, password })
  setAuth(data.access_token)
  return data
}

export async function getQuestions() {
  const { data } = await api.get('/questions')
  return data
}

export async function submitAnswers(answers, attemptId=null) {
  const payload = attemptId ? { attempt_id: attemptId, answers } : { answers }
  const { data } = await api.post('/submit', payload)
  return data
}

export async function getResultsCsv(token) {
  const url = `${API_BASE}/admin/results.csv`
  const resp = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
  if (!resp.ok) throw new Error('Failed to download CSV')
  const blob = await resp.blob()
  const disp = resp.headers.get('content-disposition') || ''
  const match = /filename\*=UTF-8''([^;]+)|filename=\"?([^\";]+)\"?/i.exec(disp)
  const filename = match ? decodeURIComponent(match[1] || match[2]) : 'results.csv'
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
}

export async function getResults() {
  const { data } = await api.get('/admin/results')
  return data
}

// MCQ endpoints
export async function createMcq(payload) {
  const { data } = await api.post('/mcq/questions', payload)
  return data
}

export async function updateMcq(id, payload) {
  const { data } = await api.put(`/mcq/questions/${id}`, payload)
  return data
}

export async function listMcq() {
  const { data } = await api.get('/mcq/questions')
  return data
}

export async function submitMcq(answers, attemptId=null) {
  const payload = attemptId ? { attempt_id: attemptId, answers } : { answers }
  const { data } = await api.post('/mcq/submit', payload)
  return data
}

// Lab endpoints
export async function listLabTasks() {
  const { data } = await api.get('/lab/tasks')
  return data
}

export async function createLabTask(form) {
  // form: FormData with fields title, instructions, marks, is_active, resource?
  const { data } = await api.post('/lab/tasks', form, { headers: { 'Content-Type': 'multipart/form-data' } })
  return data
}

export async function updateLabTask(id, form) {
  const { data } = await api.put(`/lab/tasks/${id}`, form, { headers: { 'Content-Type': 'multipart/form-data' } })
  return data
}

export async function submitLabFile(taskId, file, attemptId=null) {
  const fd = new FormData()
  fd.append('file', file)
  if (attemptId) fd.append('attempt_id', String(attemptId))
  const { data } = await api.post(`/lab/tasks/${taskId}/submit`, fd, { headers: { 'Content-Type': 'multipart/form-data' } })
  return data
}

export async function listLabSubmissions() {
  const { data } = await api.get('/lab/submissions')
  return data
}

export function downloadLabSubmissionFile(subId) {
  window.location.href = `${API_BASE}/lab/submissions/${subId}/file`
}

export async function scoreLabSubmission(subId, payload) {
  const { data } = await api.post(`/lab/submissions/${subId}/score`, payload)
  return data
}

// Exam endpoints
export async function listExams() {
  const { data } = await api.get('/exams')
  return data
}

export async function createExam(payload) {
  const { data } = await api.post('/exams', payload)
  return data
}

export async function startExam(examId) {
  const { data } = await api.post(`/exams/${examId}/start`)
  return data
}

// Attempts
export async function getAttemptSummary(attemptId) {
  const { data } = await api.get(`/attempts/${attemptId}/summary`)
  return data
}

export async function validateSection(attemptId, section, threshold=0.75) {
  const { data } = await api.post(`/attempts/${attemptId}/validate_section`, { section, threshold })
  return data
}

// Reporting (Admin)
export async function listStudentStatuses() {
  const { data } = await api.get('/admin/reporting/students')
  return data
}

export async function downloadReportCard(userId, token) {
  const url = `${API_BASE}/admin/report_card/${userId}`
  const resp = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
  if (!resp.ok) throw new Error('Failed to download report card')
  const blob = await resp.blob()
  const disp = resp.headers.get('content-disposition') || ''
  const match = /filename\*=UTF-8''([^;]+)|filename=\"?([^\";]+)\"?/i.exec(disp)
  const filename = match ? decodeURIComponent(match[1] || match[2]) : `report-${userId}.pdf`
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
}

export async function downloadReportCardsZip(token) {
  const url = `${API_BASE}/admin/report_cards.zip`
  const resp = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
  if (!resp.ok) throw new Error('Failed to download report cards zip')
  const blob = await resp.blob()
  const disp = resp.headers.get('content-disposition') || ''
  const match = /filename\*=UTF-8''([^;]+)|filename=\"?([^\";]+)\"?/i.exec(disp)
  const filename = match ? decodeURIComponent(match[1] || match[2]) : 'report-cards.zip'
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
}

// Admin: per-student views
export async function getStudentScenarioAnswers(username) {
  const { data } = await api.get(`/admin/answers/${encodeURIComponent(username)}`)
  return data
}

export async function getStudentMcqAnswers(username) {
  const { data } = await api.get(`/admin/mcq/answers/${encodeURIComponent(username)}`)
  return data
}

export async function getStudentStatus(userId) {
  const { data } = await api.get(`/admin/user/${userId}/status`)
  return data
}
