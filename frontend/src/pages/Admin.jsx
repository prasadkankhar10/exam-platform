import React, { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuth } from '../store'
import { api, createMcq, listMcq, createLabTask, listLabTasks, listLabSubmissions, scoreLabSubmission, API_BASE, getStudentScenarioAnswers, getStudentMcqAnswers, getStudentStatus, downloadReportCard, downloadReportCardsZip } from '../services/api'

export default function Admin() {
  const { token, role } = useAuth()
  const navigate = useNavigate()
  const [form, setForm] = useState({ title: '', prompt: '', expected_answer: '', marks: 1 })
  const [mcqForm, setMcqForm] = useState({ title: '', prompt: '', options: ['', '', '', ''], correct_index: 0, marks: 1 })
  const [labForm, setLabForm] = useState({ title: '', instructions: '', marks: 5, is_active: true, resource: null })
  const [list, setList] = useState([])
  const [mcqList, setMcqList] = useState([])
  const [labList, setLabList] = useState([])
  const [subs, setSubs] = useState([])
  // removed Latest Results card
  const [students, setStudents] = useState([])
  const [search, setSearch] = useState('')
  const [selectedUser, setSelectedUser] = useState(null)
  const [loading, setLoading] = useState(false)
  const [mcqAns, setMcqAns] = useState([])
  const [scenAns, setScenAns] = useState([])
  const [status, setStatus] = useState(null)
  const [latestOnly, setLatestOnly] = useState(true)

  useEffect(() => { if (!token || role !== 'admin') navigate('/login') }, [token, role])

  const load = async () => {
    setLoading(true)
    try {
      const { data } = await api.get('/questions')
      setList(data)
      setMcqList(await listMcq())
  setLabList(await listLabTasks())
  // Load lab submissions and derive student list from them + users
  setSubs(await listLabSubmissions())
  const { data: allUsers } = await api.get('/users')
  setStudents(allUsers.filter(u=>u.role==='student'))
  // Also refresh current student’s detailed data if any
  if (selectedUser) {
    await refreshSelectedUser()
  }
    } finally {
      setLoading(false)
    }
  }
  useEffect(() => { load() }, [])

  useEffect(()=>{
    (async()=>{
      if (!selectedUser) { setMcqAns([]); setScenAns([]); setStatus(null); return }
      const [m, s, st] = await Promise.all([
        getStudentMcqAnswers(selectedUser.username),
        getStudentScenarioAnswers(selectedUser.username),
        getStudentStatus(selectedUser.id)
      ])
      setMcqAns(m)
      setScenAns(s)
      setStatus(st)
    })()
  }, [selectedUser])

  const refreshSelectedUser = async () => {
    if (!selectedUser) return
    const [m, s, st] = await Promise.all([
      getStudentMcqAnswers(selectedUser.username),
      getStudentScenarioAnswers(selectedUser.username),
      getStudentStatus(selectedUser.id)
    ])
    setMcqAns(m)
    setScenAns(s)
    setStatus(st)
  }

  // Helper: pick latest record per question_id by created_at
  const latestPerQuestion = React.useCallback((rows) => {
    const map = new Map()
    for (const r of rows) {
      const key = r.question_id
      const prev = map.get(key)
      if (!prev || new Date(r.created_at) > new Date(prev.created_at)) {
        map.set(key, r)
      }
    }
    return Array.from(map.values())
  }, [])

  // Derive scores locally as a fallback when API status has zeros
  const derivedStatus = React.useMemo(() => {
    if (!selectedUser) return null
    const scenRows = latestOnly ? latestPerQuestion(scenAns) : scenAns
    const mcqRows = latestOnly ? latestPerQuestion(mcqAns) : mcqAns
    const scenScore = scenRows.reduce((s, r) => s + (r.score || 0), 0)
    const scenMax = scenRows.reduce((s, r) => s + (r.marks || 0), 0)
    const mcqScore = mcqRows.reduce((s, r) => s + (r.score || 0), 0)
    const mcqMax = mcqRows.reduce((s, r) => s + (r.marks || 0), 0)
    const userSubs = subs.filter(x => x.username === selectedUser.username)
    const reviewedSubs = userSubs.filter(x => x.status === 'reviewed' && typeof x.manual_score === 'number')
    const labScore = reviewedSubs.reduce((s, r) => s + (r.manual_score || 0), 0)
    const distinctTaskIds = Array.from(new Set(userSubs.map(x => x.task_id)))
    const labMax = distinctTaskIds.reduce((sum, tid) => {
      const task = labList.find(t => t.id === tid)
      return sum + (task?.marks || 0)
    }, 0)
    const total = scenScore + mcqScore + labScore
    const mtotal = scenMax + mcqMax + labMax
    const total_percent = mtotal > 0 ? Math.round((total / mtotal) * 10000) / 100 : 0
    return {
      user_id: selectedUser.id,
      username: selectedUser.username,
      scenario_score: scenScore,
      scenario_max: scenMax,
      mcq_score: mcqScore,
      mcq_max: mcqMax,
      lab_score: labScore,
      lab_max: labMax,
      lab_submitted: userSubs.length,
      lab_reviewed: reviewedSubs.length,
      can_generate_report: reviewedSubs.length > 0 && reviewedSubs.length === distinctTaskIds.length,
      total_percent,
    }
  }, [selectedUser, scenAns, mcqAns, subs, labList, latestOnly, latestPerQuestion])

  // Merge per-section numbers preferring derived when present, else backend
  const mergedSummary = React.useMemo(() => {
    const s = status
    const d = derivedStatus
    const pick = (sec) => {
      const dScore = d?.[`${sec}_score`] ?? 0
      const dMax = d?.[`${sec}_max`] ?? 0
      const sScore = s?.[`${sec}_score`] ?? 0
      const sMax = s?.[`${sec}_max`] ?? 0
      if ((dMax > 0) || (dScore > 0)) return { score: dScore, max: dMax }
      if ((sMax > 0) || (sScore > 0)) return { score: sScore, max: sMax }
      return { score: 0, max: 0 }
    }
    const scenario = pick('scenario')
    const mcq = pick('mcq')
    const lab = pick('lab')
    const total = scenario.score + mcq.score + lab.score
    const totalMax = scenario.max + mcq.max + lab.max
    const pct = totalMax > 0
      ? Math.round((total / totalMax) * 10000) / 100
      : (s?.total_percent ?? d?.total_percent ?? 0)
    return { scenario, mcq, lab, total_percent: pct }
  }, [status, derivedStatus])

  const save = async (e) => {
    e.preventDefault()
    await api.post('/questions', form)
    setForm({ title: '', prompt: '', expected_answer: '', marks: 1 })
    await load()
  }

  const saveMcq = async (e) => {
    e.preventDefault()
    await createMcq(mcqForm)
    setMcqForm({ title: '', prompt: '', options: ['', '', '', ''], correct_index: 0, marks: 1 })
    await load()
  }

  const saveLab = async (e) => {
    e.preventDefault()
    const fd = new FormData()
    fd.append('title', labForm.title)
    fd.append('instructions', labForm.instructions)
    fd.append('marks', String(labForm.marks))
    fd.append('is_active', String(labForm.is_active))
    if (labForm.resource) fd.append('resource', labForm.resource)
    await createLabTask(fd)
    setLabForm({ title: '', instructions: '', marks: 5, is_active: true, resource: null })
    await load()
  }

  const downloadResource = async (task) => {
    const host = window.location.hostname
    const candidates = [
      `https://${host}:8000${task.resource_url}`,
      `${API_BASE}${task.resource_url}`,
    ]
    for (const url of candidates) {
      try {
        const resp = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
        if (!resp.ok) continue
        const blob = await resp.blob()
        const disp = resp.headers.get('content-disposition') || ''
        let filename = `${task.title || 'resource'}`
        const match = /filename\*=UTF-8''([^;]+)|filename=\"?([^\";]+)\"?/i.exec(disp)
        if (match) filename = decodeURIComponent(match[1] || match[2])
        const link = document.createElement('a')
        link.href = URL.createObjectURL(blob)
        link.download = filename
        document.body.appendChild(link)
        link.click()
        link.remove()
        return
      } catch {}
    }
    alert('Unable to download resource')
  }

  const downloadSubmission = async (sub) => {
    try {
      const url = `${API_BASE}/lab/submissions/${sub.id}/file`
      const resp = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
      if (!resp.ok) throw new Error('Download failed')
      const blob = await resp.blob()
      const disp = resp.headers.get('content-disposition') || ''
      let filename = sub.upload_filename || 'submission'
      const match = /filename\*=UTF-8''([^;]+)|filename=\"?([^\";]+)\"?/i.exec(disp)
      if (match) filename = decodeURIComponent(match[1] || match[2])
      const link = document.createElement('a')
      link.href = URL.createObjectURL(blob)
      link.download = filename
      document.body.appendChild(link)
      link.click()
      link.remove()
    } catch (e) {
      alert('Unable to download submission')
    }
  }

  return (
    <div className="grid md:grid-cols-2 gap-6">
      <div className="md:col-span-2 flex items-center justify-between">
        <h1 className="text-xl font-semibold">Admin Panel</h1>
        <div className="flex items-center gap-2">
          <button className="btn" onClick={load} disabled={loading}>{loading ? 'Refreshing…' : 'Reload'}</button>
        </div>
      </div>

  {/* Latest Results card removed as requested */}
      <div className="card">
        <h2 className="font-semibold mb-3">Create Question</h2>
        <form className="space-y-2" onSubmit={save}>
          <input className="input" placeholder="Title" value={form.title} onChange={(e)=>setForm({...form, title:e.target.value})} required />
          <textarea className="input min-h-[100px]" placeholder="Prompt" value={form.prompt} onChange={(e)=>setForm({...form, prompt:e.target.value})} required />
          <textarea className="input min-h-[100px]" placeholder="Expected Answer" value={form.expected_answer} onChange={(e)=>setForm({...form, expected_answer:e.target.value})} required />
          <input className="input" type="number" min="0" step="0.5" placeholder="Marks" value={form.marks} onChange={(e)=>setForm({...form, marks:parseFloat(e.target.value)})} />
          <button className="btn">Save</button>
        </form>
      </div>

      <div className="card">
        <h2 className="font-semibold mb-3">Active Questions</h2>
        <ul className="space-y-2">
          {list.map(q => (
            <li key={q.id} className="border rounded p-2">
              <div className="font-semibold">{q.title} <span className="text-xs text-gray-500">({q.marks} marks)</span></div>
              <div className="text-sm text-gray-600">{q.prompt.slice(0,120)}{q.prompt.length>120?'…':''}</div>
            </li>
          ))}
        </ul>
      </div>

      <div className="card md:col-span-2">
        <h2 className="font-semibold mb-3">Create MCQ</h2>
        <form className="grid gap-2" onSubmit={saveMcq}>
          <input className="input" placeholder="Title" value={mcqForm.title} onChange={(e)=>setMcqForm({...mcqForm, title:e.target.value})} required />
          <textarea className="input" placeholder="Prompt" value={mcqForm.prompt} onChange={(e)=>setMcqForm({...mcqForm, prompt:e.target.value})} required />
          <div className="grid md:grid-cols-2 gap-2">
            {mcqForm.options.map((opt,idx)=> (
              <input key={idx} className="input" placeholder={`Option ${idx+1}`} value={opt} onChange={(e)=>{
                const opts=[...mcqForm.options]; opts[idx]=e.target.value; setMcqForm({...mcqForm, options:opts})
              }} />
            ))}
          </div>
          <div className="grid md:grid-cols-3 gap-2 items-center">
            <label className="text-sm">Correct Index (0-3)</label>
            <input className="input" type="number" min="0" max="3" value={mcqForm.correct_index} onChange={(e)=>setMcqForm({...mcqForm, correct_index:parseInt(e.target.value)})} />
            <input className="input" type="number" min="0" step="0.5" placeholder="Marks" value={mcqForm.marks} onChange={(e)=>setMcqForm({...mcqForm, marks:parseFloat(e.target.value)})} />
          </div>
          <button className="btn w-full">Save MCQ</button>
        </form>
        <div className="mt-3">
          <h3 className="font-semibold mb-2">MCQ List</h3>
          <ul className="space-y-2">
            {mcqList.map(q=> (
              <li key={q.id} className="border rounded p-2">
                <div className="font-semibold">{q.title} <span className="text-xs text-gray-500">({q.marks} marks)</span></div>
                <div className="text-sm text-gray-600">{q.prompt}</div>
                <ol className="list-decimal pl-6">
                  {q.options.map((o,i)=>(<li key={i}>{o}</li>))}
                </ol>
              </li>
            ))}
          </ul>
        </div>
      </div>

      <div className="card md:col-span-2">
        <h2 className="font-semibold mb-3">Create Lab Task</h2>
        <form className="grid gap-2" onSubmit={saveLab}>
          <input className="input" placeholder="Title" value={labForm.title} onChange={(e)=>setLabForm({...labForm, title:e.target.value})} required />
          <textarea className="input" placeholder="Instructions" value={labForm.instructions} onChange={(e)=>setLabForm({...labForm, instructions:e.target.value})} required />
          <div className="grid md:grid-cols-3 gap-2 items-center">
            <input className="input" type="number" min="0" step="0.5" placeholder="Marks" value={labForm.marks} onChange={(e)=>setLabForm({...labForm, marks:parseFloat(e.target.value)})} />
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={labForm.is_active} onChange={(e)=>setLabForm({...labForm, is_active:e.target.checked})} /> Active</label>
            <input className="input" type="file" onChange={(e)=>setLabForm({...labForm, resource:e.target.files?.[0]||null})} />
          </div>
          <button className="btn w-full">Save Lab Task</button>
        </form>
        <div className="mt-3">
          <h3 className="font-semibold mb-2">Lab Tasks</h3>
          <ul className="space-y-2">
            {labList.map(t=> (
              <li key={t.id} className="border rounded p-2">
                <div className="font-semibold">{t.title} <span className="text-xs text-gray-500">({t.marks} marks)</span></div>
                <div className="text-sm whitespace-pre-wrap">{t.instructions}</div>
                {t.resource_url && (
                  <button type="button" className="text-blue-600" onClick={() => downloadResource(t)}>Download resource</button>
                )}
              </li>
            ))}
          </ul>
        </div>
      </div>

      <div className="card md:col-span-2">
        <div className="flex items-center justify-between mb-3">
          <h2 className="font-semibold">Students</h2>
          <div className="flex gap-2">
            <input className="input" placeholder="Search by username" value={search} onChange={(e)=>setSearch(e.target.value)} />
            <button className="btn" onClick={load} disabled={loading}>{loading?'Reloading…':'Reload'}</button>
          </div>
        </div>
        <div className="grid md:grid-cols-3 gap-4">
          <div className="border rounded p-2 max-h-[70vh] overflow-auto">
            <ul className="space-y-1">
              {students.filter(s=> s.username.toLowerCase().includes(search.toLowerCase())).map(s=> (
                <li key={s.id}>
                  <button className={`w-full text-left px-2 py-1 rounded ${selectedUser?.id===s.id?'bg-blue-50':'hover:bg-gray-50'}`} onClick={()=>setSelectedUser(s)}>
                    {s.username}
                  </button>
                </li>
              ))}
            </ul>
          </div>
          <div className="md:col-span-2">
            {!selectedUser ? (
              <div className="text-gray-600">Select a student to view their profile.</div>
            ) : (
              <div>
                <div className="flex items-center justify-between mb-2">
                  <h3 className="font-semibold">Profile: {selectedUser.username}</h3>
                  <button className="btn" onClick={refreshSelectedUser}>Refresh student data</button>
                </div>
                <div className="grid gap-3">
                  {/* Per-student result summary */}
                  <div className="border rounded p-3">
                    <div className="flex items-center justify-between mb-2">
                      <div className="font-semibold">Result Summary</div>
                      <div className="text-sm text-gray-700">Final: {mergedSummary ? `${mergedSummary.total_percent}%` : '-'}</div>
                    </div>
                    {mergedSummary ? (
                      <div className="grid md:grid-cols-3 gap-3 text-sm">
                        <div className="border rounded p-2">
                          <div className="font-semibold">Scenario</div>
                          <div>{mergedSummary.scenario.score} / {mergedSummary.scenario.max}</div>
                        </div>
                        <div className="border rounded p-2">
                          <div className="font-semibold">MCQ</div>
                          <div>{mergedSummary.mcq.score} / {mergedSummary.mcq.max}</div>
                        </div>
                        <div className="border rounded p-2">
                          <div className="font-semibold">Lab</div>
                          <div>{mergedSummary.lab.score} / {mergedSummary.lab.max}</div>
                        </div>
                      </div>
                    ) : (
                      <div className="text-sm text-gray-600">No status available.</div>
                    )}
                  </div>

                  <div className="flex items-center justify-between">
                    <div className="text-sm text-gray-700">Answers & Submissions</div>
                    <div className="flex gap-2">
                      <button className="btn" disabled={!status?.can_generate_report} onClick={async()=>{
                        try { await downloadReportCard(selectedUser.id, token) } catch { alert('Failed to generate certificate') }
                      }}>Generate Certificate (PDF)</button>
                      <button className="btn" onClick={async()=>{
                        try { await downloadReportCardsZip(token) } catch { alert('Failed to download all certificates') }
                      }}>Generate All Certificates (ZIP)</button>
                    </div>
                  </div>
                  <div className="border rounded p-2">
                    <h4 className="font-semibold mb-1">Lab Submissions</h4>
                    <div className="overflow-x-auto">
                      <table className="min-w-full text-sm">
                        <thead>
                          <tr className="text-left border-b">
                            <th className="p-2">Task</th>
                            <th className="p-2">File</th>
                            <th className="p-2">Score</th>
                            <th className="p-2">Status</th>
                            <th className="p-2">Actions</th>
                          </tr>
                        </thead>
                        <tbody>
                          {subs.filter(x=>x.username===selectedUser.username).map((s)=> (
                            <tr key={s.id} className="border-b">
                              <td className="p-2 whitespace-nowrap">{s.task_title}</td>
                              <td className="p-2"><button className="text-blue-600" onClick={()=>downloadSubmission(s)}>Download</button></td>
                              <td className="p-2 whitespace-nowrap">{s.manual_score ?? '-'}</td>
                              <td className="p-2 whitespace-nowrap">{s.status}</td>
                              <td className="p-2">
                                <form className="flex gap-2 items-center" onSubmit={async (e)=>{e.preventDefault();
                                  const score = parseFloat(e.currentTarget.score.value);
                                  const feedback = e.currentTarget.feedback.value;
                                  await scoreLabSubmission(s.id, { manual_score: score, feedback });
                                  await load();
                                }}>
                                  <input name="score" className="input w-24" type="number" min="0" step="0.5" placeholder="Score" />
                                  <input name="feedback" className="input" placeholder="Feedback" />
                                  <button className="btn">Save</button>
                                </form>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                  <div className="border rounded p-2">
                    <div className="flex items-center justify-between mb-1">
                      <h4 className="font-semibold">MCQ Answers</h4>
                      <label className="text-sm flex items-center gap-2"><input type="checkbox" checked={latestOnly} onChange={(e)=>setLatestOnly(e.target.checked)} /> Latest per question</label>
                    </div>
                    <div className="overflow-x-auto">
                      <table className="min-w-full text-sm">
                        <thead>
                          <tr className="text-left border-b">
                            <th className="p-2">Question</th>
                            <th className="p-2">Selected</th>
                            <th className="p-2">Correct</th>
                            <th className="p-2">Score</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(latestOnly ? latestPerQuestion(mcqAns) : mcqAns).map((a)=> (
                            <tr key={`${a.question_id}-${a.created_at}`} className="border-b">
                              <td className="p-2">{a.title}</td>
                              <td className="p-2">{a.selected_index}</td>
                              <td className="p-2">{a.correct_index}</td>
                              <td className="p-2">{a.score} / {a.marks}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                  <div className="border rounded p-2">
                    <div className="flex items-center justify-between mb-1">
                      <h4 className="font-semibold">Scenario Answers</h4>
                      <label className="text-sm flex items-center gap-2"><input type="checkbox" checked={latestOnly} onChange={(e)=>setLatestOnly(e.target.checked)} /> Latest per question</label>
                    </div>
                    <div className="overflow-x-auto">
                      <table className="min-w-full text-sm">
                        <thead>
                          <tr className="text-left border-b">
                            <th className="p-2">Question</th>
                            <th className="p-2">Response</th>
                            <th className="p-2">Score</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(latestOnly ? latestPerQuestion(scenAns) : scenAns).map((a)=> (
                            <tr key={`${a.question_id}-${a.created_at}`} className="border-b">
                              <td className="p-2">{a.title}</td>
                              <td className="p-2 max-w-xl"><div className="whitespace-pre-wrap">{a.response}</div></td>
                              <td className="p-2 whitespace-nowrap">{a.score} / {a.marks}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

    </div>
  )
}
