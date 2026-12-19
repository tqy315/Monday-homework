import { useEffect, useRef, useState } from "react";
import {
  CirclePause,
  CirclePlay,
  LocateFixed,
  MapPin,
  RotateCcw,
} from "lucide-react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { Place } from "../api/types";
import { AmapView } from "../map/AmapView";
import { Card, EmptyState, PageTitle, StatusPill } from "../components/Layout";
import { useCityQuest } from "../App";

export function MovementPage() {
  const state = useCityQuest();
  const [places, setPlaces] = useState<Place[]>([]);
  const [arrivals, setArrivals] = useState<Record<string, unknown>[]>([]);
  const [visibleTrail, setVisibleTrail] = useState(state.trail);
  const [replayIndex, setReplayIndex] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [trailFeedback, setTrailFeedback] = useState("");
  const inFlight = useRef(false);
  const stateRef = useRef(state);
  stateRef.current = state;
  useEffect(() => {
    setVisibleTrail(state.trail);
  }, [state.trail]);
  useEffect(() => {
    void api
      .listPlaces()
      .then(setPlaces)
      .catch(() => undefined);
    if (state.exploration)
      void api
        .arrivals(state.exploration.session_id)
        .then(setArrivals)
        .catch(() => undefined);
  }, [state.exploration?.session_id]);
  const session = state.exploration;
  const targetStop =
    state.itinerary?.stops.find((stop) => stop.status === "in_progress") ||
    state.itinerary?.stops.find((stop) => stop.status === "planned");
  const targetPlace = places.find(
    (place) => place.id === targetStop?.place_id && place.coordinates,
  );
  const performDemoMove = async (direction: string) => {
    if (!session || session.mode !== "teacher_demo" || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    const result = await state.run(
      () => api.demoMove(session.session_id, direction, session.state_revision),
      state.setExploration,
    );
    if (result) await state.refresh().catch(() => undefined);
    setBusy(false);
    inFlight.current = false;
  };
  useEffect(() => {
    if (!session || session.mode !== "teacher_demo") return;
    const keymap: Record<string, string> = {
      ArrowUp: "up",
      ArrowDown: "down",
      ArrowLeft: "left",
      ArrowRight: "right",
    };
    const keydown = (event: KeyboardEvent) => {
      const direction = keymap[event.key];
      if (!direction || (event.target as HTMLElement)?.tagName === "INPUT")
        return;
      event.preventDefault();
      if (!event.repeat) void performDemoMove(direction);
    };
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  }, [session?.session_id, session?.state_revision, session?.mode]);
  const updateGps = () => {
    if (!session || !navigator.geolocation) {
      state.setNotice("此浏览器不支持 Geolocation。");
      return;
    }
    setBusy(true);
    navigator.geolocation.getCurrentPosition(
      async (position) => {
        const result = await state.run(
          () =>
            api.updatePosition(
              session.session_id,
              {
                longitude: position.coords.longitude,
                latitude: position.coords.latitude,
                coordinate_system: "WGS84",
              },
              position.coords.accuracy,
              new Date(position.timestamp).toISOString(),
              session.state_revision,
            ),
          state.setExploration,
        );
        if (result) await state.refresh().catch(() => undefined);
        setBusy(false);
      },
      (error) => {
        state.setNotice(
          error.code === error.PERMISSION_DENIED
            ? "定位权限被拒绝。"
            : error.code === error.TIMEOUT
              ? "定位请求超时。"
              : "当前无法获取设备位置。",
        );
        setBusy(false);
      },
      { enableHighAccuracy: true, timeout: 12000, maximumAge: 0 },
    );
  };
  const demoControl = async (action: "pause" | "resume" | "reset") => {
    if (!session) return;
    setBusy(true);
    const result = await state.run(
      () => api.demoAction(session.session_id, action, session.state_revision),
      state.setExploration,
    );
    if (result) await state.refresh().catch(() => undefined);
    setBusy(false);
  };
  const teleport = async (place: Place) => {
    if (!session || !place.coordinates) return;
    const point =
      place.coordinates.coordinate_system === "GCJ02"
        ? place.coordinates
        : (await api.convertCoordinates([place.coordinates], "GCJ02"))
            .points[0];
    const result = await state.run(
      () => api.demoTeleport(session.session_id, point, session.state_revision),
      state.setExploration,
    );
    if (result) await state.refresh().catch(() => undefined);
  };
  const triggerArrival = async () => {
    if (
      !session ||
      !state.itinerary ||
      session.itinerary_id !== state.itinerary.itinerary_id
    ) {
      state.setNotice(
        "该探索会话未绑定当前行程。请先创建行程，再创建关联该行程的探索会话。",
      );
      return;
    }
    const target =
      state.itinerary.stops.find((stop) => stop.status === "in_progress") ||
      state.itinerary.stops.find((stop) => stop.status === "planned");
    if (!target) return;
    const response = await state.run(() =>
      api.demoArrival(
        session.session_id,
        target.place_id,
        session.state_revision,
      ),
    );
    if (response) {
      await state.refresh().catch(() => undefined);
      await api
        .arrivals(session.session_id)
        .then(setArrivals)
        .catch(() => undefined);
    }
  };
  const clearTrail = async () => {
    if (!session || busy) return;
    setBusy(true);
    setTrailFeedback("");
    const result = await state.run(
      () => api.clearTrail(session.session_id),
      (cleared) => {
        state.setTrail([]);
        setVisibleTrail([]);
        setReplayIndex(null);
        setTrailFeedback(`已从服务器删除 ${cleared.deleted_count} 个轨迹点。`);
      },
    );
    if (!result) setTrailFeedback("服务器未确认清空，当前轨迹保留。");
    setBusy(false);
  };
  useEffect(() => {
    if (replayIndex === null || !visibleTrail.length) return;
    if (replayIndex >= visibleTrail.length) {
      setReplayIndex(null);
      return;
    }
    const timer = window.setTimeout(() => setReplayIndex(replayIndex + 1), 450);
    return () => window.clearTimeout(timer);
  }, [replayIndex, visibleTrail.length]);
  if (!session)
    return (
      <div className="workspace-page">
        <PageTitle title="移动、轨迹与到达" />
        <Card>
          <EmptyState
            title="尚未创建探索会话"
            detail="先在地图探索中授权位置并创建 Normal 或 Teacher Demo 会话。"
          />
          <Link className="button primary" to="/explore">
            前往探索
          </Link>
        </Card>
      </div>
    );
  const mapTrail =
    replayIndex === null ? visibleTrail : visibleTrail.slice(0, replayIndex);
  return (
    <div className="workspace-page">
      <PageTitle
        eyebrow="位置会话"
        title="移动、轨迹与到达"
        description="位置来源和 discontinuity 来自 F1/F2/F3 后端记录。"
        action={
          <StatusPill
            kind={session.mode === "teacher_demo" ? "mock" : "success"}
          >
            {session.mode === "teacher_demo"
              ? "Teacher Demo · Mock"
              : "Normal · 客户端报告位置"}
          </StatusPill>
        }
      />
      <div className="movement-grid">
        <aside className="movement-sidebar">
          <Card>
            <div className="row-between">
              <h2>探索状态</h2>
              <StatusPill kind="success">{session.status}</StatusPill>
            </div>
            <div className="metrics-list">
              <div>
                <span>当前坐标</span>
                <strong>
                  {session.current_position
                    ? `${session.current_position.point.latitude.toFixed(5)}, ${session.current_position.point.longitude.toFixed(5)}`
                    : "等待位置"}
                </strong>
              </div>
              <div>
                <span>位置来源</span>
                <strong>
                  {session.current_position?.source || "尚无位置"}
                </strong>
              </div>
              <div>
                <span>发现地点</span>
                <strong>{state.discoveries.length}</strong>
              </div>
              <div>
                <span>轨迹点</span>
                <strong>{state.trail.length}</strong>
              </div>
              <div>
                <span>位置更新时间</span>
                <strong>
                  {session.current_position
                    ? new Date(
                        session.current_position.received_at,
                      ).toLocaleTimeString()
                    : "—"}
                </strong>
              </div>
            </div>
            {session.mode === "normal" ? (
              <button
                className="button primary full-width"
                onClick={updateGps}
                disabled={busy}
              >
                <LocateFixed size={16} />
                {busy ? "正在定位…" : "更新设备位置"}
              </button>
            ) : (
              <>
                <div className="keyboard-pad">
                  <button onClick={() => void performDemoMove("up")}>↑</button>
                  <div>
                    <button onClick={() => void performDemoMove("left")}>
                      ←
                    </button>
                    <button onClick={() => void performDemoMove("down")}>
                      ↓
                    </button>
                    <button onClick={() => void performDemoMove("right")}>
                      →
                    </button>
                  </div>
                  <small>
                    方向键也可控制 · 每步 {session.demo_move_step_m} 米
                  </small>
                </div>
                <div className="button-row">
                  <button
                    className="button secondary compact"
                    onClick={() =>
                      void demoControl(
                        session.status === "paused" ? "resume" : "pause",
                      )
                    }
                    disabled={busy}
                  >
                    {session.status === "paused" ? (
                      <CirclePlay size={15} />
                    ) : (
                      <CirclePause size={15} />
                    )}
                    {session.status === "paused" ? "继续" : "暂停"}
                  </button>
                  <button
                    className="button ghost compact"
                    onClick={() => void demoControl("reset")}
                    disabled={busy}
                  >
                    <RotateCcw size={15} />
                    重置
                  </button>
                </div>
                <div className="teleport-list">
                  <strong>传送到已知地点</strong>
                  {places
                    .filter((place) => place.coordinates)
                    .slice(0, 5)
                    .map((place) => (
                      <button
                        key={place.id}
                        onClick={() => void teleport(place)}
                      >
                        <MapPin size={14} />
                        {place.name}
                      </button>
                    ))}
                </div>
                <button
                  className="button secondary full-width"
                  onClick={() => void triggerArrival()}
                  disabled={!state.itinerary}
                >
                  手动触发行程到达
                </button>
              </>
            )}
          </Card>
          <Card>
            <div className="row-between">
              <h3>到达事件</h3>
              <span>{arrivals.length}</span>
            </div>
            {arrivals.length ? (
              arrivals.map((arrival, index) => (
                <div className="event-row" key={String(arrival.id || index)}>
                  <span className="event-check">✓</span>
                  <span>
                    <b>
                      {places.find((place) => place.id === arrival.place_id)
                        ?.name || String(arrival.place_id)}
                    </b>
                    <small>
                      {String(arrival.source)} · {String(arrival.occurred_at)}
                    </small>
                  </span>
                </div>
              ))
            ) : (
              <p className="small muted-text">
                尚无到达记录。位置移动不会自动打开景点介绍。
              </p>
            )}
          </Card>
        </aside>
        <section className="card movement-map">
          <div className="map-panel-head">
            <div>
              <strong>移动轨迹</strong>
              <span>
                {targetPlace
                  ? `目标围栏半径 ${targetPlace.geofence_radius_m} 米 · discontinuity 会断开轨迹线段`
                  : "尚无已定位行程目标的 Geofence"}
              </span>
            </div>
            <div className="button-row">
              <button
                className="text-button"
                onClick={() => {
                  setReplayIndex(replayIndex === null ? 0 : null);
                }}
              >
                {replayIndex === null ? "回放轨迹" : "停止回放"}
              </button>
              <button
                className="text-button"
                onClick={() => void clearTrail()}
                disabled={busy || visibleTrail.length === 0}
                title="删除当前探索会话的服务器轨迹记录"
              >
                {busy ? "正在清空…" : "清空轨迹"}
              </button>
            </div>
          </div>
          {trailFeedback && <p className="small muted-text" role="status">{trailFeedback}</p>}
          <AmapView
            places={places}
            current={session.current_position?.point}
            trail={mapTrail}
            geofence={
              targetPlace?.coordinates
                ? {
                    point: targetPlace.coordinates,
                    radius_m: targetPlace.geofence_radius_m,
                  }
                : null
            }
          />
          <div className="trail-table">
            {visibleTrail
              .slice(-8)
              .reverse()
              .map((point) => (
                <div key={point.trail_point_id}>
                  <span>#{point.sequence_number}</span>
                  <strong>{point.source}</strong>
                  <span>{point.point.coordinate_system}</span>
                  <StatusPill kind={point.is_mock ? "mock" : "neutral"}>
                    {point.is_discontinuity
                      ? "不连续"
                      : point.is_mock
                        ? "Demo / Mock"
                        : "客户端报告"}
                  </StatusPill>
                </div>
              ))}
          </div>
        </section>
      </div>
    </div>
  );
}
