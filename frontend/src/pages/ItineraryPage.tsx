import { useEffect, useMemo, useState } from "react";
import {
  Check,
  History,
  MapPin,
  Plus,
  Route as RouteIcon,
  X,
} from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { DailyPlan, Itinerary, Place, TripPlanningRequest } from "../api/types";
import { AmapView } from "../map/AmapView";
import { Card, EmptyState, PageTitle, StatusPill } from "../components/Layout";
import { useCityQuest } from "../App";

function daysForEditing(itinerary: Itinerary): DailyPlan[] {
  if (itinerary.daily_plan?.length) return itinerary.daily_plan.map((day) => ({ ...day, stops: day.stops.map((stop) => ({ ...stop })) }));
  const planning = itinerary.planning_request;
  const dates: string[] = [];
  if (planning?.start_date && planning.end_date) {
    const cursor = new Date(`${planning.start_date}T12:00:00`);
    const end = new Date(`${planning.end_date}T12:00:00`);
    while (cursor <= end && dates.length < 14) {
      dates.push(cursor.toISOString().slice(0, 10));
      cursor.setDate(cursor.getDate() + 1);
    }
  }
  if (!dates.length) dates.push(new Date().toISOString().slice(0, 10));
  return dates.map((date, index) => ({
    date,
    theme: `第 ${index + 1} 天`,
    overview: "手动调整每日地点和顺序。",
    stops: index === 0 ? itinerary.stops.filter((stop) => stop.status !== "removed").map((stop, stopIndex) => ({
      place_id: stop.place_id,
      arrival_time: stop.arrival_time_estimate?.slice(11, 16) || `${String(9 + stopIndex * 2).padStart(2, "0")}:00`,
      visit_duration_min: Math.max(15, Math.round(stop.visit_duration_estimate_min || 60)),
      notes: "建议安排",
      schedule_is_suggestion: true,
    })) : [],
    notes: "",
    route_support: "no_interplace_route",
    route_distance_m: null,
    route_duration_s: null,
    route_provider_names: [],
    is_mock: false,
  }));
}

function canonicalCityId(value: string | undefined): string {
  const normalized = (value || "").trim().toLowerCase();
  return normalized === "长沙" || normalized === "changsha" ? "changsha" : normalized || "changsha";
}

function colorRoutesByStopStatus(
  route: Itinerary["route_segments"],
  stops: { place_id: string; status: string }[],
) {
  const statuses = new Map(stops.map((stop) => [stop.place_id, stop.status]));
  return route.map((segment) => ({
    ...segment,
    route_status: statuses.get(segment.from_place_id) === "completed"
      && statuses.get(segment.to_place_id) === "completed"
      ? "completed" as const
      : "upcoming" as const,
  }));
}

export function ItineraryPage() {
  const state = useCityQuest();
  const navigate = useNavigate();
  const [places, setPlaces] = useState<Place[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [title, setTitle] = useState("长沙城市探索");
  const [history, setHistory] = useState<Itinerary[]>([]);
  const [loading, setLoading] = useState(false);
  const [destination, setDestination] = useState("长沙");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [travelers, setTravelers] = useState(1);
  const [revisionPrompt, setRevisionPrompt] = useState("");
  const [editDays, setEditDays] = useState<DailyPlan[]>([]);
  const [manualStatus, setManualStatus] = useState("");
  const [editBaseline, setEditBaseline] = useState("");
  const [visitedPlaceIds, setVisitedPlaceIds] = useState<string[]>([]);
  const [visitedBaseline, setVisitedBaseline] = useState("");
  const [interests, setInterests] = useState(["历史文化", "自然风光", "博物馆"]);
  const [customInterests, setCustomInterests] = useState("");
  const [pace, setPace] = useState<TripPlanningRequest["pace"]>("moderate");
  const [travelPreference, setTravelPreference] = useState<TripPlanningRequest["travel_preference"]>("walking");
  const [mustVisit, setMustVisit] = useState("");
  const [excludedTypes, setExcludedTypes] = useState("");
  const [specialRequirements, setSpecialRequirements] = useState("");
  const [candidateMapDate, setCandidateMapDate] = useState("");
  const candidate = state.candidate;
  const candidateDays = candidate?.daily_plan || [];
  const editBase = candidate || state.itinerary;
  const travelPreferenceLabel = {
    walking: "步行",
    public_transport: "公共交通",
    driving: "驾车",
    mixed: "混合交通",
  }[travelPreference];
  const selectedMapDay = candidateDays.find((day) => day.date === candidateMapDate) || candidateDays[0];
  useEffect(() => {
    if (editBase) {
      const nextDays = daysForEditing(editBase);
      const nextVisited = editBase.stops
        .filter((stop) => stop.status === "completed" || stop.status === "in_progress")
        .map((stop) => stop.place_id)
        .sort();
      setEditDays(nextDays);
      setEditBaseline(JSON.stringify(nextDays));
      setVisitedPlaceIds(nextVisited);
      setVisitedBaseline(JSON.stringify(nextVisited));
      setManualStatus("");
    }
  }, [editBase?.itinerary_version_id]);
  const hasUnsavedEdits =
    JSON.stringify(editDays) !== editBaseline
    || JSON.stringify([...visitedPlaceIds].sort()) !== visitedBaseline
    || revisionPrompt.trim().length > 0;
  const exitToExplore = () => {
    if (hasUnsavedEdits && !window.confirm("放弃本次未保存的编辑内容？")) return;
    navigate("/explore", {
      state: {
        placeProposalContext: state.itinerary
          ? {
              itineraryId: state.itinerary.itinerary_id,
              candidateVersionNumber: candidate?.version_number,
            }
          : undefined,
      },
    });
  };
  const discardLocalEdits = () => {
    if (!hasUnsavedEdits || !editBase) return;
    if (!window.confirm("放弃本次未保存的编辑内容？")) return;
    const nextDays = daysForEditing(editBase);
    const nextVisited = editBase.stops
      .filter((stop) => stop.status === "completed" || stop.status === "in_progress")
      .map((stop) => stop.place_id)
      .sort();
    setEditDays(nextDays);
    setEditBaseline(JSON.stringify(nextDays));
    setVisitedPlaceIds(nextVisited);
    setVisitedBaseline(JSON.stringify(nextVisited));
    setRevisionPrompt("");
    setManualStatus("已放弃本地编辑，服务端行程未改变。");
  };
  const archiveCurrentItinerary = async () => {
    if (!state.itinerary) return;
    if (!window.confirm("结束当前行程？结束后可以开始新的行程，当前行程历史和轨迹会保留。")) return;
    const archived = await state.run(() => api.archiveItinerary(
      state.itinerary!.itinerary_id,
      state.itinerary!.state_revision,
    ));
    if (archived) {
      state.setItinerary(null);
      state.setCandidate(null);
      state.setWorkflow(null);
      setManualStatus("");
    }
  };
  useEffect(() => {
    const cityId = canonicalCityId(editBase?.planning_request?.destination_city_id);
    void api
      .listPlaces(cityId)
      .then(setPlaces)
      .catch(() => undefined);
  }, [editBase?.itinerary_version_id]);
  useEffect(() => {
    if (state.itinerary)
      void api
        .itineraryHistory(state.itinerary.itinerary_id)
        .then(setHistory)
        .catch(() => undefined);
  }, [state.itinerary?.itinerary_id, state.itinerary?.state_revision]);
  const allPlaces = useMemo(
    () => [
      ...new Map(
        [...places, ...state.discoveries.map((item) => item.place)].map((p) => [
          p.id,
          p,
        ]),
      ).values(),
    ],
    [places, state.discoveries],
  );
  const savedPlaces = useMemo(() => {
    const savedIds = new Set(
      state.discoveries
        .filter((item) => item.is_saved)
        .map((item) => item.place.id),
    );
    return allPlaces.filter((place) => savedIds.has(place.id));
  }, [allPlaces, state.discoveries]);
  const placeName = (id: string) =>
    allPlaces.find((place) => place.id === id)?.name ||
    candidate?.stops.find((stop) => stop.place_id === id)?.place_name ||
    state.itinerary?.stops.find((stop) => stop.place_id === id)?.place_name ||
    "地点资料暂缺";
  const renderDays = (days: DailyPlan[]) => (
    <div className="multi-day-plan">
      {days.map((day) => (
        <section className="trip-day" key={day.date}>
          <div className="row-between">
            <div>
              <span className="eyebrow">{day.date}</span>
              <h3>{day.theme}</h3>
            </div>
            {day.is_mock && <StatusPill kind="mock">含 Mock 路线</StatusPill>}
          </div>
          <p>{day.overview}</p>
          <div className="trip-day-stops">
            {day.stops.map((stop, index) => {
              const place = allPlaces.find((item) => item.id === stop.place_id);
              return (
                <div className="trip-day-stop" key={stop.place_id}>
                  <div className="place-photo-placeholder" aria-label="没有可验证的地点照片">
                    <MapPin size={18} />
                    <small>暂无可靠照片</small>
                  </div>
                  <div className="timeline-index">{index + 1}</div>
                  <div className="timeline-copy">
                    <Link to={`/places/${stop.place_id}`}>
                    <strong>{place?.name || placeName(stop.place_id)}</strong>
                    </Link>
                    <small>{stop.arrival_time} 建议到达 · 建议停留 {stop.visit_duration_min} 分钟</small>
                    <small>{place?.category || "类别未知"}{place?.address ? ` · ${place.address}` : ""}</small>
                    {stop.notes && <small>{stop.notes}</small>}
                  </div>
                </div>
              );
            })}
          </div>
          <div className="trip-day-route">
            {day.route_support === "provider_walking" ? (
              <span>高德步行 Provider 路线 · {((day.route_distance_m || 0) / 1000).toFixed(1)} 公里 · {Math.round((day.route_duration_s || 0) / 60)} 分钟</span>
            ) : day.route_support === "unsupported_transport" ? (
              <span>该交通方式暂不支持真实路线计算，路线距离和耗时未估算。</span>
            ) : <span>当日没有景点间路线段。</span>}
          </div>
          {day.notes && <p className="small muted-text">{day.notes}</p>}
        </section>
      ))}
    </div>
  );
  const create = async () => {
    setLoading(true);
    const created = await state.run(
      () => api.createItinerary(title, selected, state.exploration?.session_id),
      (itinerary) => state.setItinerary(itinerary),
    );
    if (created) {
      setSelected([]);
      await state.refresh().catch(() => undefined);
    }
    setLoading(false);
  };
  const createAIPlan = async () => {
    if (!startDate || !endDate) return;
    setLoading(true);
    const input: TripPlanningRequest = {
      owner_id: "local-explorer",
      destination: destination.trim(),
      destination_city_id: canonicalCityId(destination),
      start_date: startDate,
      end_date: endDate,
      travelers,
      interests: [...new Set([...interests, ...splitLines(customInterests)])].slice(0, 8),
      pace,
      travel_preference: travelPreference,
      must_visit: splitLines(mustVisit),
      excluded_types: splitLines(excludedTypes),
      special_requirements: specialRequirements.trim(),
    };
    const result = await state.run(() => api.createAITripPlan(input), (workflow) => {
      state.setWorkflow(workflow);
      state.setItinerary(workflow.current || null);
      state.setCandidate(workflow.candidate || null);
      setCandidateMapDate(workflow.candidate?.daily_plan?.[0]?.date || "");
    });
    if (result?.candidate) {
      const savedPlaces = await api.listPlaces(input.destination_city_id).catch(() => []);
      setPlaces(savedPlaces);
      await state.refresh().catch(() => undefined);
    }
    setLoading(false);
  };
  const confirm = async (action: "accept" | "reject") => {
    if (!state.itinerary || !state.candidate) return;
    const fresh = await api
      .itinerary(state.itinerary.itinerary_id)
      .catch(() => state.itinerary);
    if (!fresh) return;
    setLoading(true);
    const result = await state.run(
      () =>
        api.confirmItinerary(fresh.itinerary_id, action, fresh.state_revision),
      (itinerary) => {
        state.setItinerary(itinerary);
        state.setCandidate(null);
      },
    );
    if (result) {
      state.setWorkflow(null);
      await state.refresh().catch(() => undefined);
    }
    setLoading(false);
  };
  const submitAIRevision = async () => {
    if (!editBase || !revisionPrompt.trim()) return;
    const response = await state.run(
      () => api.createAIItineraryRevision(
        editBase.itinerary_id,
        state.itinerary!.state_revision,
        editBase.version_number,
        revisionPrompt.trim(),
        state.exploration?.session_id,
      ),
      (workflow) => {
        state.setWorkflow(workflow);
        if (workflow.candidate) state.setCandidate(workflow.candidate);
      },
    );
    if (response) {
      setRevisionPrompt("");
      if (response.candidate) await state.refresh().catch(() => undefined);
    }
  };
  const submitManualRevision = async () => {
    if (!editBase || !state.itinerary) return;
    const response = await state.run(
      () => api.createManualItineraryRevision(
        editBase.itinerary_id,
        state.itinerary!.state_revision,
        editBase.version_number,
        editDays.map((day) => ({
          date: day.date,
          theme: day.theme,
          overview: day.overview,
          notes: day.notes,
          stops: day.stops.map((stop) => ({
            place_id: stop.place_id,
            arrival_time: "09:00",
            visit_duration_min: stop.visit_duration_min,
            notes: stop.notes,
          })),
        })),
        state.exploration?.session_id,
        visitedPlaceIds,
      ),
      (workflow) => {
        state.setWorkflow(workflow);
        if (workflow.candidate) state.setCandidate(workflow.candidate);
      },
    );
    if (response) {
      setManualStatus(response.candidate ? "已根据真实步行路线自动安排时间，候选版本已生成。" : "未创建候选版本。");
      if (response.candidate) await state.refresh().catch(() => undefined);
    }
  };
  const moveEditedStop = (dayIndex: number, stopIndex: number, direction: -1 | 1) => {
    setEditDays((current) => current.map((day, index) => {
      if (index !== dayIndex) return day;
      const target = stopIndex + direction;
      if (target < 0 || target >= day.stops.length) return day;
      const stops = [...day.stops];
      [stops[stopIndex], stops[target]] = [stops[target], stops[stopIndex]];
      return { ...day, stops };
    }));
  };
  const moveEditedStopToDay = (fromDay: number, stopIndex: number, toDay: number) => {
    if (fromDay === toDay) return;
    setEditDays((current) => {
      const next = current.map((day) => ({ ...day, stops: [...day.stops] }));
      const [stop] = next[fromDay].stops.splice(stopIndex, 1);
      next[toDay].stops.push(stop);
      return next;
    });
  };
  const toggle = (id: string) =>
    setSelected((old) =>
      old.includes(id) ? old.filter((item) => item !== id) : [...old, id],
    );
  return (
    <div className="workspace-page">
      <PageTitle
        eyebrow="行程工作区"
        title="规划城市行程"
        description="明确选择地点后生成真实路线方案，任何候选都需要你确认。"
        action={
          state.itinerary && (
            <div className="button-row">
              <Link className="button secondary" to="/route">
                <RouteIcon size={16} /> 查看活动路线
              </Link>
              <Link
                className="button primary"
                to="/explore"
                state={{ placeProposalContext: {
                  itineraryId: state.itinerary.itinerary_id,
                  candidateVersionNumber: candidate?.version_number,
                } }}
              >
                搜索并加入地点
              </Link>
              <button className="button secondary" onClick={() => void archiveCurrentItinerary()}>
                结束当前行程
              </button>
            </div>
          )
        }
      />
      {!state.itinerary || (state.itinerary.stops.length === 0 && !candidate) ? (
        <div className="planning-layout">
          <Card className="ai-trip-form">
            <div className="row-between">
              <div>
                <span className="eyebrow">AI 自动规划</span>
                <h2>告诉 CITY QUEST 你的旅行需求</h2>
                <p className="small muted-text">AI 会搜索真实地点并生成待确认的多日方案。</p>
              </div>
              <StatusPill kind="warning">候选需确认</StatusPill>
            </div>
            <div className="trip-form-grid">
              <label className="field-label">目的地<input value={destination} onChange={(event) => setDestination(event.target.value)} maxLength={100} /></label>
              <label className="field-label">旅行人数<input type="number" min={1} max={20} value={travelers} onChange={(event) => setTravelers(Number(event.target.value))} /></label>
              <label className="field-label">开始日期<input type="date" value={startDate} onChange={(event) => setStartDate(event.target.value)} /></label>
              <label className="field-label">结束日期<input type="date" value={endDate} min={startDate || undefined} onChange={(event) => setEndDate(event.target.value)} /></label>
              <label className="field-label">旅行节奏<select value={pace} onChange={(event) => setPace(event.target.value as TripPlanningRequest["pace"])}><option value="relaxed">轻松</option><option value="moderate">适中</option><option value="packed">紧凑</option></select></label>
              <label className="field-label">交通偏好<select value={travelPreference} onChange={(event) => setTravelPreference(event.target.value as TripPlanningRequest["travel_preference"])}><option value="walking">步行</option><option value="public_transport">公共交通</option><option value="driving">驾车</option><option value="mixed">混合交通</option></select></label>
            </div>
            <div className="interest-picker">
              <strong>兴趣偏好</strong>
              <div>
                {["历史文化", "自然风光", "博物馆", "建筑", "美食", "购物", "娱乐", "亲子活动", "户外活动"].map((interest) => (
                  <label key={interest}><input type="checkbox" checked={interests.includes(interest)} onChange={() => setInterests((old) => old.includes(interest) ? old.filter((item) => item !== interest) : [...old, interest])} />{interest}</label>
                ))}
              </div>
            </div>
            <label className="field-label">其他兴趣<textarea value={customInterests} onChange={(event) => setCustomInterests(event.target.value)} placeholder="每行一个兴趣，最多与上方合计 8 项" rows={2} /></label>
            <div className="trip-form-grid">
              <label className="field-label">必须游览的地点<textarea value={mustVisit} onChange={(event) => setMustVisit(event.target.value)} placeholder="每行一个地点名称" rows={2} /></label>
              <label className="field-label">不想去的地点类型<textarea value={excludedTypes} onChange={(event) => setExcludedTypes(event.target.value)} placeholder="每行一种类型" rows={2} /></label>
            </div>
            <label className="field-label">特殊要求<textarea value={specialRequirements} onChange={(event) => setSpecialRequirements(event.target.value)} placeholder="例如每天留出午休时间" rows={3} maxLength={1000} /></label>
            <button className="button primary" disabled={loading || !destination.trim() || !startDate || !endDate || !interests.length} onClick={() => void createAIPlan()}>
              {loading ? "AI 正在规划…" : "生成多日候选行程"}
            </button>
            <p className="small muted-text">路线距离和耗时只显示 Provider 返回的数据。地点没有可靠照片时使用占位显示。</p>
          </Card>
          {state.workflow && !state.workflow.candidate && (
            <Card className="ai-trip-form">
              <span className="eyebrow">最近一次规划结果</span>
              <p className="small">状态：{String(state.workflow.workflow.status || state.workflow.workflow.loop_status || "未提供")}</p>
              {state.workflow.workflow.terminal_reason && <p className="small">终止原因：{String(state.workflow.workflow.terminal_reason)}</p>}
              {state.workflow.workflow.critic_findings?.map((finding, index) => <p className="small muted-text" key={`${index}-${finding}`}>{finding}</p>)}
              <Link to="/agents">查看真实 Loop Trace</Link>
            </Card>
          )}
          <Card className="selection-card">
            <div className="row-between">
              <div>
                <h2>手动选择地点</h2>
                <p className="small muted-text">
                  手动建行程只显示你已收藏的地点。
                </p>
              </div>
              <StatusPill>{selected.length} 已选</StatusPill>
            </div>
            <label className="field-label">
              行程名称
              <input
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                maxLength={300}
              />
            </label>
            {savedPlaces.length === 0 ? (
              <EmptyState
                title="暂无收藏地点"
                detail="先在探索页收藏地点，再回来创建手动行程。"
              />
            ) : (
              <div className="selectable-list">
                {savedPlaces.map((place) => (
                  <label className="selectable-place" key={place.id}>
                    <input
                      type="checkbox"
                      checked={selected.includes(place.id)}
                      onChange={() => toggle(place.id)}
                    />
                    <span className="place-pin">
                      <MapPin size={15} />
                    </span>
                    <span className="select-place-copy">
                      <b>{place.name}</b>
                      <small>
                        {place.address || place.subcategory || place.category}
                      </small>
                    </span>
                    <StatusPill
                      kind={place.source_type === "demo" ? "mock" : "neutral"}
                    >
                      {place.source_type === "demo" ? "Mock" : "Provider"}
                    </StatusPill>
                  </label>
                ))}
              </div>
            )}
            <button
              className="button primary full-width"
              disabled={!selected.length || loading}
              onClick={() => void create()}
            >
              <Plus size={16} />
              {loading ? "正在规划路线…" : "创建手动行程"}
            </button>
          </Card>
          <Card className="planning-aside">
            <h2>
              <RouteIcon size={18} />
              路线规划
            </h2>
            <div className="planning-fact">
              <span>交通方式</span>
              <strong>{travelPreferenceLabel}</strong>
            </div>
            <div className="planning-fact">
              <span>路线来源</span>
              <strong>已配置的地图 Provider</strong>
            </div>
            <div className="planning-fact">
              <span>方案状态</span>
              <strong>手动创建版本立即成为活动版本</strong>
            </div>
            <p className="small muted-text">
              初始行程会请求真实路线 Provider。若 Provider
              未配置，服务会返回明确错误且不会创建行程。
            </p>
          </Card>
        </div>
      ) : (
        <div className="itinerary-layout">
          <div className="itinerary-main">
            <Card className="revision-card">
              <div className="row-between">
                <div>
                  <span className="eyebrow">行程修改</span>
                  <h2>基于版本 #{editBase?.version_number} 修改</h2>
                  <p className="small muted-text">
                    {candidate
                      ? "正在编辑待确认候选。提交后会生成替代候选，活动版本保持不变。"
                      : "所有修改都会生成待确认候选，活动版本保持不变。"}
                  </p>
                </div>
                <StatusPill kind={candidate ? "warning" : "neutral"}>{candidate ? "候选编辑" : "活动版本编辑"}</StatusPill>
              </div>
              <div className="button-row edit-exit-actions">
                <button className="button secondary compact" onClick={exitToExplore}>
                  返回探索
                </button>
                <button className="button ghost compact" disabled={!hasUnsavedEdits} onClick={discardLocalEdits}>
                  放弃本次编辑
                </button>
              </div>
              <label className="field-label">
                AI 对话式修改
                <textarea
                  value={revisionPrompt}
                  onChange={(event) => setRevisionPrompt(event.target.value)}
                  placeholder="例如：把第二天安排得轻松一些，保留必去地点，并把湖南省博物馆放到第一天上午。"
                  maxLength={2000}
                  rows={3}
                />
              </label>
              <button className="button primary" disabled={loading || !revisionPrompt.trim()} onClick={() => void submitAIRevision()}>
                {loading ? "Super Agent 正在处理…" : "让 AI 生成修改候选"}
              </button>
              {state.workflow && (
              <div className="revision-feedback" aria-live="polite">
                <span>修改状态：{String(state.workflow.workflow.status || state.workflow.workflow.loop_status || "处理中")}</span>
                {state.workflow.workflow.status === "clarification_required" && (
                  <small>需要补充：{(state.workflow.workflow.clarification_questions as string[] | undefined)?.join("；") || "请说明要修改的地点或日期。"}</small>
                )}
                <Link to="/agents">查看 Agent 执行记录</Link>
              </div>
              )}
            </Card>
            <Card className="manual-editor">
              <div className="row-between">
                <div>
                  <span className="eyebrow">手动行程编辑</span>
                  <h2>调整地点与每日安排</h2>
                </div>
                <small className="muted-text">编辑基准 #{editBase?.version_number} · 到达时间由路线自动安排</small>
              </div>
              {editDays.map((day, dayIndex) => (
                <section className="manual-edit-day" key={day.date}>
                  <div className="row-between">
                    <div>
                      <span className="eyebrow">{day.date}</span>
                      <input
                        className="manual-day-theme"
                        aria-label={`${day.date} 行程主题`}
                        value={day.theme}
                        onChange={(event) => setEditDays((current) => current.map((item, index) => index === dayIndex ? { ...item, theme: event.target.value } : item))}
                      />
                    </div>
                    <small>{day.stops.length} 个地点</small>
                  </div>
                  {day.stops.map((stop, stopIndex) => {
                    const saved = editBase?.stops.find((item) => item.place_id === stop.place_id);
                    const protectedStop = !!saved && (saved.status !== "planned" || saved.is_locked);
                    return (
                      <div className="manual-edit-stop" key={`${day.date}-${stop.place_id}`}>
                        <div className="manual-stop-copy">
                          <strong>{placeName(stop.place_id)}</strong>
                          <div className="manual-stop-time">
                            <span className="small muted-text">到达时间将根据真实步行路线自动安排</span>
                            <label>停留分钟<input type="number" min={15} max={480} step={15} disabled={protectedStop} value={stop.visit_duration_min} onChange={(event) => setEditDays((current) => current.map((item, index) => index === dayIndex ? { ...item, stops: item.stops.map((value, row) => row === stopIndex ? { ...value, visit_duration_min: Number(event.target.value) } : value) } : item))} /></label>
                          </div>
                          {protectedStop && <small>{saved?.status}{saved?.is_locked ? " · 锁定" : ""}</small>}
                        </div>
                        <div className="manual-stop-actions">
                          <label>
                            参观状态
                            <select
                              aria-label={`${placeName(stop.place_id)}参观状态`}
                              disabled={protectedStop}
                              value={visitedPlaceIds.includes(stop.place_id) ? "visited" : "unvisited"}
                              onChange={(event) => setVisitedPlaceIds((current) => {
                                if (event.target.value === "visited") {
                                  return current.includes(stop.place_id) ? current : [...current, stop.place_id];
                                }
                                return current.filter((id) => id !== stop.place_id);
                              })}
                            >
                              <option value="unvisited">未参观</option>
                              <option value="visited">已参观</option>
                            </select>
                          </label>
                          <button className="button secondary compact" disabled={protectedStop || stopIndex === 0} onClick={() => moveEditedStop(dayIndex, stopIndex, -1)}>上移</button>
                          <button className="button secondary compact" disabled={protectedStop || stopIndex === day.stops.length - 1} onClick={() => moveEditedStop(dayIndex, stopIndex, 1)}>下移</button>
                          <select
                            aria-label={`移动${placeName(stop.place_id)}到其他日期`}
                            disabled={protectedStop || editDays.length < 2}
                            value={dayIndex}
                            onChange={(event) => moveEditedStopToDay(dayIndex, stopIndex, Number(event.target.value))}
                          >
                            {editDays.map((option, index) => <option key={option.date} value={index}>{option.date}</option>)}
                          </select>
                          <button
                            className="button secondary compact"
                            disabled={protectedStop}
                            onClick={() => setEditDays((current) => current.map((item, index) => index === dayIndex ? { ...item, stops: item.stops.filter((_, stopAt) => stopAt !== stopIndex) } : item))}
                          >
                            删除
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </section>
              ))}
              {manualStatus && <p className="small muted-text" role="status">{manualStatus}</p>}
              <button className="button primary" disabled={loading || !editDays.length || !editDays.some((day) => day.stops.length)} onClick={() => void submitManualRevision()}>
                {loading ? "正在重算路线…" : "保存为待确认候选"}
              </button>
              <p className="small muted-text">新增地点请前往探索页面搜索并加入候选。</p>
            </Card>
            <Card>
              <div className="row-between">
                <div>
                  <span className="eyebrow">活动行程</span>
                  <h2>{String(state.itinerary.title || "长沙城市探索")}</h2>
                </div>
                <StatusPill kind="success">
                  活动版本 #{state.itinerary.version_number}
                </StatusPill>
              </div>
              <p className="small muted-text">活动行程包含 {state.itinerary.stops.length} 个地点。接受候选前，此版本保持不变。</p>
              <Link className="button secondary compact" to="/route">查看活动路线</Link>
            </Card>
            <Card>
              <div className="row-between">
                <h2>
                  <History size={18} />
                  版本历史
                </h2>
                <span className="small muted-text">
                  {history.length} 个版本
                </span>
              </div>
              <div className="history-list">
                {history.map((version) => (
                  <div key={version.itinerary_version_id}>
                    <span>版本 #{version.version_number}</span>
                    <StatusPill
                      kind={
                        version.status === "active"
                          ? "success"
                          : version.status === "candidate"
                            ? "warning"
                            : "neutral"
                      }
                    >
                      {version.status}
                    </StatusPill>
                    <small>{version.created_reason || "行程更新"}</small>
                  </div>
                ))}
              </div>
            </Card>
          </div>
          <aside className="candidate-column">
            {candidate ? (
              <Card className="candidate-card">
                <div className="row-between">
                  <span className="eyebrow">待确认候选</span>
                  <StatusPill kind="warning">待确认</StatusPill>
                </div>
                <h2>候选版本 #{candidate.version_number}</h2>
                {state.workflow?.change && (
                  <div className="revision-diff">
                    <strong>相对编辑基准的变化</strong>
                    <small>新增：{((state.workflow.change.added_place_ids as string[] | undefined) || []).map(placeName).join("、") || "无"}</small>
                    <small>删除：{((state.workflow.change.removed_place_ids as string[] | undefined) || []).map(placeName).join("、") || "无"}</small>
                    <small>移动或顺序变化：{((state.workflow.change.moved_place_ids as string[] | undefined) || []).map(placeName).join("、") || "无"}</small>
                    <small>调整日期：{((state.workflow.change.changed_day_dates as string[] | undefined) || []).join("、") || "无"}</small>
                    <small>路线段：{state.itinerary?.route_segments.length || 0} → {candidate.route_segments.length}，候选路线已按新日程重新校验。</small>
                    {typeof state.workflow.workflow.change_reason === "string" && <small>修改请求：{state.workflow.workflow.change_reason}</small>}
                  </div>
                )}
                {candidateDays.length ? (
                  <>
                    <div className="ai-plan-map">
                      <label className="map-day-select">
                        地图日期
                        <select
                          value={selectedMapDay?.date || ""}
                          onChange={(event) => setCandidateMapDate(event.target.value)}
                        >
                          {candidateDays.map((day) => (
                            <option key={day.date} value={day.date}>{day.date} · {day.theme}</option>
                          ))}
                        </select>
                      </label>
                      <AmapView
                        places={allPlaces.filter((place) => selectedMapDay?.stops.some((stop) => stop.place_id === place.id))}
                        route={colorRoutesByStopStatus(candidate.route_segments.filter((leg) => {
                          const ids = new Set(selectedMapDay?.stops.map((stop) => stop.place_id) || []);
                          return ids.has(leg.from_place_id) && ids.has(leg.to_place_id);
                        }), candidate.stops)}
                      />
                      <div className="route-legend" aria-label="路线状态图例">
                        <span><i className="route-legend-swatch completed" />已完成路线</span>
                        <span><i className="route-legend-swatch upcoming" />未完成路线</span>
                      </div>
                    </div>
                    {renderDays(candidateDays)}
                  </>
                ) : null}
                {!candidateDays.length && <div className="timeline">
                  {candidate.stops.map((stop, index) => (
                    <div className="timeline-stop" key={stop.place_id}>
                      <div className="timeline-index">{index + 1}</div>
                      <div className="timeline-copy">
                        <strong>{placeName(stop.place_id)}</strong>
                        <small>{stop.status}</small>
                      </div>
                    </div>
                  ))}
                </div>}
                <div className="button-row">
                  <Link
                    className="button secondary"
                    to="/explore"
                    state={{ placeProposalContext: {
                      itineraryId: state.itinerary.itinerary_id,
                      candidateVersionNumber: candidate.version_number,
                    } }}
                  >
                    进入地图探索
                  </Link>
                  <button
                    className="button primary"
                    disabled={loading}
                    onClick={() => void confirm("accept")}
                  >
                    <Check size={16} />
                    接受
                  </button>
                  <button
                    className="button secondary"
                    disabled={loading}
                    onClick={() => void confirm("reject")}
                  >
                    <X size={16} />
                    拒绝
                  </button>
                </div>
                <p className="small muted-text">
                  接受候选前，当前活动行程保持不变。
                </p>
              </Card>
            ) : (
              <Card>
                <EmptyState
                  title="暂无待确认方案"
                  detail="加入地点后，Route Agent 将通过路线 Provider 生成候选版本。"
                />
              </Card>
            )}
            {state.workflow && (
              <Card>
                <span className="eyebrow">工作流结果</span>
                <p className="small">{String(state.workflow.workflow.status || state.workflow.workflow.loop_status || "未提供状态")}</p>
                {state.workflow.workflow.terminal_reason && <p className="small">终止原因：{String(state.workflow.workflow.terminal_reason)}</p>}
                {state.workflow.workflow.critic_findings?.map((finding, index) => <p className="small muted-text" key={`${index}-${finding}`}>{finding}</p>)}
                <Link to="/agents">查看 Agent 执行记录</Link>
              </Card>
            )}
          </aside>
        </div>
      )}
    </div>
  );
}

function splitLines(value: string): string[] {
  return [...new Set(value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean))];
}
