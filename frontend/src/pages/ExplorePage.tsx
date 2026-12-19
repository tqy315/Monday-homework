import { useEffect, useRef, useState } from "react";
import { Bookmark, LocateFixed, MapPin, Search, Sparkles } from "lucide-react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { Coordinates, Place } from "../api/types";
import { AmapView } from "../map/AmapView";
import { Card, EmptyState, PageTitle, StatusPill } from "../components/Layout";
import { useCityQuest } from "../App";
import { selectNearbyDiscoveries, uniquePlaces } from "./explorePresentation";

function canonicalCityId(value: string | undefined): string {
  const normalized = (value || "").trim().toLowerCase();
  return normalized === "长沙" || normalized === "changsha" ? "changsha" : normalized || "changsha";
}

export function ExplorePage() {
  const state = useCityQuest();
  const navigate = useNavigate();
  const location = useLocation();
  const [city, setCity] = useState(
    (location.state as { city?: string } | null)?.city ||
      state.itinerary?.planning_request?.destination ||
      "长沙",
  );
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<Place[]>([]);
  const [searchState, setSearchState] = useState("");
  const [searchMode, setSearchMode] = useState(false);
  const [busy, setBusy] = useState(false);
  const [chosenPlace, setChosenPlace] = useState<Place | null>(null);
  const [mapFeedback, setMapFeedback] = useState("");
  const searchRequest = useRef(0);
  const teleportRequest = useRef(0);
  const routeState = location.state as {
    city?: string;
    placeProposalContext?: { itineraryId: string; candidateVersionNumber?: number };
  } | null;
  const canAddPlaceToCandidate =
    !!state.itinerary &&
    state.itinerary.itinerary_status === "active" &&
    routeState?.placeProposalContext?.itineraryId === state.itinerary.itinerary_id &&
    (state.candidate
      ? (state.candidate.daily_plan?.length || 0) > 0 && routeState.placeProposalContext.candidateVersionNumber === state.candidate.version_number
      : routeState.placeProposalContext.candidateVersionNumber === undefined);

  useEffect(() => {
    const destination = state.itinerary?.planning_request?.destination;
    if (!routeState?.city && destination) setCity(destination);
  }, [state.itinerary?.itinerary_id, state.itinerary?.planning_request?.destination]);

  useEffect(() => {
    if (!state.exploration) return;
    let active = true;
    void api
      .discoveries(state.exploration.session_id)
      .then((value) => {
        if (active) state.setDiscoveries(value);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [state.exploration?.session_id]);
  const search = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!query.trim()) return;
    const requestNumber = ++searchRequest.current;
    setSearchMode(true);
    setResults([]);
    setChosenPlace(null);
    setBusy(true);
    setSearchState("正在搜索地点…");
    try {
      const searchCityId = canonicalCityId(
        state.itinerary?.planning_request?.destination_city_id || state.exploration?.city_id,
      );
      const response = await state.run(() =>
        api.searchPlaces(query.trim(), city, 20, searchCityId),
      );
      if (requestNumber !== searchRequest.current) return;
      if (response) {
        setResults(uniquePlaces(response.places.map((entry) => entry.place)));
        setSearchState(
          response.is_mock
            ? "搜索结果来自明确标记的 Mock Provider。"
            : `地点来源：${response.provider_name}`,
        );
      } else {
        setResults([]);
        setSearchState("搜索失败，未显示附近发现结果作为替代。");
      }
    } finally {
      if (requestNumber === searchRequest.current) setBusy(false);
    }
  };
  const clearSearch = () => {
    searchRequest.current += 1;
    setQuery("");
    setResults([]);
    setSearchMode(false);
    setSearchState("");
    setChosenPlace(null);
  };
  const updateQuery = (value: string) => {
    setQuery(value);
    if (!value.trim() && searchMode) clearSearch();
  };
  const requestLocation = () =>
    new Promise<GeolocationPosition>((resolve, reject) => {
      if (!navigator.geolocation) {
        reject(new Error("此浏览器不支持定位。"));
        return;
      }
      navigator.geolocation.getCurrentPosition(resolve, reject, {
        enableHighAccuracy: true,
        timeout: 12000,
        maximumAge: 0,
      });
    });
  const start = async (mode: "normal" | "teacher_demo") => {
    setBusy(true);
    try {
      const position = await requestLocation();
      const startPoint = {
        longitude: position.coords.longitude,
        latitude: position.coords.latitude,
        coordinate_system: "WGS84" as const,
      };
      const session = await api.createExploration(
        mode,
        state.itinerary?.itinerary_id,
        mode === "teacher_demo" ? startPoint : undefined,
      );
      state.setExploration(session);
      if (mode === "normal") {
        const updated = await api.updatePosition(
          session.session_id,
          startPoint,
          position.coords.accuracy,
          new Date(position.timestamp).toISOString(),
          session.state_revision,
        );
        state.setExploration(updated);
        await state.refresh();
      }
      if (mode === "teacher_demo") await state.refresh();
      setSearchState(
        mode === "normal"
          ? "浏览器位置已提交。服务端仅接收客户端报告，未验证硬件来源。"
          : "已创建 Teacher Demo 会话，位置明确标记为演示来源。",
      );
    } catch (error) {
      setSearchState(
        error instanceof GeolocationPositionError &&
          error.code === error.PERMISSION_DENIED
          ? "定位权限被拒绝。请在浏览器设置中授权后重试。"
          : error instanceof Error
            ? error.message
            : "无法获取位置。",
      );
    } finally {
      setBusy(false);
    }
  };
  const discover = async () => {
    if (!state.exploration) return;
    setBusy(true);
    const updated = await state.run(
      () => api.exploration(state.exploration!.session_id),
      state.setExploration,
    );
    if (updated) await state.refresh().catch(() => undefined);
    setBusy(false);
  };
  const addPlaceToCandidate = async (place: Place) => {
    if (!canAddPlaceToCandidate || !state.itinerary || busy) return;
    const itineraryId = state.itinerary.itinerary_id;
    setBusy(true);
    const result = await state.run(async () => {
      const current = await api.itinerary(itineraryId);
      const history = await api.itineraryHistory(itineraryId);
      if (current.itinerary_status !== "active") {
        throw new Error("当前行程已不再活动，请返回行程页面刷新状态。");
      }
      const pending = history.find((version) => version.status === "candidate");
      if (pending) {
        if (pending.version_number !== routeState?.placeProposalContext?.candidateVersionNumber || !(pending.daily_plan?.length)) {
          throw new Error("待确认候选已变化或缺少每日计划，请返回行程页面刷新后重试。");
        }
        if (pending.stops.some((stop) => stop.place_id === place.id)) {
          throw new Error("该地点已在待确认候选中。");
        }
        const days = (pending.daily_plan || []).map((day, index) => ({
          date: day.date,
          theme: day.theme,
          overview: day.overview,
          notes: day.notes,
          stops: index === 0
            ? [...day.stops.map(({ place_id, arrival_time, visit_duration_min, notes }) => ({ place_id, arrival_time, visit_duration_min, notes })), {
                place_id: place.id,
                arrival_time: suggestedArrivalTime(day.stops),
                visit_duration_min: 60,
                notes: "从探索搜索加入",
              }]
            : day.stops.map(({ place_id, arrival_time, visit_duration_min, notes }) => ({ place_id, arrival_time, visit_duration_min, notes })),
        }));
        return api.createManualItineraryRevision(
          itineraryId,
          current.state_revision,
          pending.version_number,
          days,
          state.exploration?.session_id,
        );
      }
      return api.proposePlace(
        itineraryId,
        place.id,
        current.state_revision,
        state.exploration?.session_id,
      );
    }, (workflow) => {
      state.setWorkflow(workflow);
      state.setItinerary(workflow.current || state.itinerary);
      state.setCandidate(workflow.candidate || null);
    });
    if (result?.candidate) {
      setMapFeedback(`${place.name} 已加入待确认候选，活动行程尚未改变。`);
      navigate("/itinerary");
    } else if (result) {
      setMapFeedback("地点没有加入候选，请查看行程工作流结果和错误信息。");
    }
    setBusy(false);
  };
  const toggleSavedPlace = async (placeId: string) => {
    if (!state.exploration) return;
    const discovery = state.discoveries.find((item) => item.place.id === placeId);
    const updated = await state.run(
      () => api.saveDiscovery(state.exploration!.session_id, placeId, !(discovery?.is_saved ?? false)),
    );
    if (updated) {
      const known = state.discoveries.some((item) => item.place.id === placeId);
      state.setDiscoveries(known
        ? state.discoveries.map((item) => item.place.id === placeId ? updated : item)
        : [...state.discoveries, updated]);
    }
  };
  const teleportFromMap = async (point: Coordinates) => {
    if (busy) return;
    const requestNumber = ++teleportRequest.current;
    const session = state.exploration;
    if (session?.mode === "normal") {
      setMapFeedback("当前会话使用设备 GPS，地图点击不会改写真实定位。");
      return;
    }
    setBusy(true);
    setMapFeedback("正在更新演示位置…");
    const updated = session
      ? await state.run(
          () => api.demoTeleport(session.session_id, point, session.state_revision),
          state.setExploration,
        )
      : await state.run(
          () => api.createExploration("teacher_demo", state.itinerary?.itinerary_id, point),
          state.setExploration,
        );
    if (requestNumber !== teleportRequest.current) return;
    if (updated) {
      await state.refresh().catch(() => undefined);
      setMapFeedback("演示位置已更新，附近发现正在刷新。位置来源保留为 Demo。");
    } else {
      setMapFeedback("演示位置更新失败，当前位置未改变。");
    }
    setBusy(false);
  };
  const nearbyDiscoveries = selectNearbyDiscoveries(
    state.discoveries.filter((item) => item.discovery_source !== "search_result"),
    state.exploration?.current_position?.point,
  );
  const nearbyPlaces = nearbyDiscoveries.map((item) => item.place);
  const activePlaces = searchMode ? uniquePlaces(results) : nearbyPlaces;
  return (
    <div className="workspace-page">
      <PageTitle
        eyebrow="长沙 · 城市探索"
        title="发现身边的城市"
        description="搜索地点，或在移动过程中触发真实的周边发现。"
      />
      <div className="explore-layout">
        <aside className="explore-sidebar">
          <Card className="sidebar-card">
            <div className="city-line">
              <div>
                <span className="eyebrow">探索城市</span>
                <h2>{city}</h2>
              </div>
              <span className="city-badge">首发城市</span>
            </div>
            <form className="search-form" onSubmit={search}>
              <div className="search-box">
                <Search size={16} />
                <input
                  value={query}
                  onChange={(e) => updateQuery(e.target.value)}
                  placeholder="搜索地点、景点或博物馆"
                />
              </div>
              <button className="button primary compact" disabled={busy}>
                {busy ? "处理中" : "搜索"}
              </button>
              {(searchMode || query) && (
                <button
                  type="button"
                  className="button ghost compact"
                  onClick={clearSearch}
                  disabled={busy}
                >
                  清空
                </button>
              )}
            </form>
            {searchState && <p className="inline-status">{searchState}</p>}
            <div className="section-separator" />
            <div className="row-between section-label">
              <strong>附近发现</strong>
              <span className="count-badge">{nearbyDiscoveries.length}</span>
            </div>
            {state.exploration && (
              <button className="button ghost compact" onClick={() => void discover()} disabled={busy}>
                <Sparkles size={15} /> 刷新附近发现
              </button>
            )}
            {searchMode ? (
              <p className="small muted-text">
                当前显示本次搜索结果，后台附近发现刷新不会覆盖搜索地图。
              </p>
            ) : nearbyDiscoveries.length === 0 ? (
              <EmptyState
                title="尚无发现地点"
                detail="移动达到触发阈值后，后端 Discovery Service 会搜索附近地点。"
              />
            ) : (
              <div className="place-list compact-list">
                {nearbyDiscoveries.map((item) => (
                  <div className="place-row" key={item.place.id}>
                    <button
                      className="place-row-main"
                      onClick={() => navigate(`/places/${item.place.id}`)}
                    >
                      <span className="place-pin">
                        <MapPin size={15} />
                      </span>
                      <span>
                        <b>{item.place.name}</b>
                        <small>
                          {item.place.subcategory || item.place.category}
                        </small>
                      </span>
                    </button>
                    <StatusPill kind={item.is_mock ? "mock" : "neutral"}>
                      {item.status}
                    </StatusPill>
                    <button
                      className="icon-button"
                      title={item.is_saved ? "取消收藏" : "收藏"}
                      aria-label={`${item.is_saved ? "取消收藏" : "收藏"} ${item.place.name}`}
                      disabled={busy}
                      onClick={() => void toggleSavedPlace(item.place.id)}
                    >
                      <Bookmark size={16} fill={item.is_saved ? "currentColor" : "none"} />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </Card>
        </aside>
        <section className="map-panel card">
          <div className="map-panel-head">
            <div>
              <strong>地图探索</strong>
              <span>
                {state.exploration?.current_position
                  ? `${state.exploration.current_position.point.latitude.toFixed(5)}, ${state.exploration.current_position.point.longitude.toFixed(5)} · ${state.exploration.current_position.point.coordinate_system}`
                  : "地图位置等待会话数据"}
              </span>
            </div>
            <Link className="map-tool" to="/route">
              行程路线
            </Link>
            {!state.exploration && (
              <button className="map-tool" onClick={() => void start("normal")} disabled={busy}>
                <LocateFixed size={15} /> 使用设备位置
              </button>
            )}
          </div>
          <AmapView
            places={activePlaces}
            current={state.exploration?.current_position?.point}
            onSelectPlace={setChosenPlace}
            onMapClick={(point) => void teleportFromMap(point)}
          />
          <p className="small muted-text map-interaction-hint">
            {state.exploration?.mode === "normal"
              ? "当前使用设备 GPS；点击地图不会修改真实定位。"
              : "点击地图空白区域设置演示位置；点击地点 Marker 仅查看详情。"}
          </p>
          {mapFeedback && <p className="small muted-text" role="status">{mapFeedback}</p>}
          {chosenPlace && (
            <div className="map-selection">
              <button
                className="selection-close"
                onClick={() => setChosenPlace(null)}
              >
                ×
              </button>
              <span className="eyebrow">地点</span>
              <strong>{chosenPlace.name}</strong>
              <small>{chosenPlace.address || "地址暂无数据"}</small>
              <Link to={`/places/${chosenPlace.id}`} state={location.state}>查看详情</Link>
            </div>
          )}
          <div className="map-legend">
            <span>
              <i className="legend-dot current" />
              当前位置
            </span>
            <span>
              <i className="legend-dot found" />
              发现地点
            </span>
          </div>
        </section>
      </div>
      {searchMode && results.length > 0 && (
        <section className="results-section">
          <div className="row-between">
            <h2>搜索结果</h2>
            <span>{results.length} 个地点</span>
          </div>
          <div className="place-cards">
            {results.map((place) => (
              <Card key={place.id} className="result-card">
                <div className="result-art">
                  <MapPin size={22} />
                </div>
                <div className="result-copy">
                  <Link to={`/places/${place.id}`} className="result-title" state={location.state}>
                    {place.name}
                  </Link>
                  <p>{place.address || "暂无地址"}</p>
                  <StatusPill
                    kind={place.source_type === "demo" ? "mock" : "neutral"}
                  >
                    {place.source_name} · {place.verification_status}
                  </StatusPill>
                </div>
                <div className="result-actions">
                  <button
                    className="icon-button"
                    title={state.discoveries.some((item) => item.place.id === place.id) ? "收藏状态" : "仅已发现地点可收藏"}
                    disabled={!state.exploration || busy}
                    onClick={() => void toggleSavedPlace(place.id)}
                  >
                    <Bookmark size={17} fill={state.discoveries.some((item) => item.place.id === place.id && item.is_saved) ? "currentColor" : "none"} />
                  </button>
                  {canAddPlaceToCandidate && (
                    <button
                      className="button secondary compact"
                      disabled={busy || !!state.candidate?.stops.some((stop) => stop.place_id === place.id) || (!state.candidate && !!state.itinerary?.stops.some((stop) => stop.place_id === place.id))}
                      onClick={() => void addPlaceToCandidate(place)}
                    >
                      {state.candidate?.stops.some((stop) => stop.place_id === place.id) || (!state.candidate && state.itinerary?.stops.some((stop) => stop.place_id === place.id)) ? "已在行程中" : "加入候选"}
                    </button>
                  )}
                </div>
              </Card>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

function suggestedArrivalTime(stops: { arrival_time: string; visit_duration_min: number }[]): string {
  const lastStop = stops.at(-1);
  if (!lastStop) return "09:00";
  const [hours, minutes] = lastStop.arrival_time.split(":").map(Number);
  const nextMinute = Math.min(hours * 60 + minutes + lastStop.visit_duration_min + 30, 18 * 60);
  return `${String(Math.floor(nextMinute / 60)).padStart(2, "0")}:${String(nextMinute % 60).padStart(2, "0")}`;
}
