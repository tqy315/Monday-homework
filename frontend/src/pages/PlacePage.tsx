import { useEffect, useState } from "react";
import { ArrowLeft, Bookmark } from "lucide-react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import type { Place } from "../api/types";
import { Card, PageTitle } from "../components/Layout";
import { useCityQuest } from "../App";

export function PlacePage() {
  const { placeId = "" } = useParams();
  const state = useCityQuest();
  const navigate = useNavigate();
  const location = useLocation();
  const proposalContext = (location.state as { placeProposalContext?: { itineraryId: string; candidateVersionNumber?: number } } | null)?.placeProposalContext;
  const canAddToPlan = !!state.itinerary && proposalContext?.itineraryId === state.itinerary.itinerary_id;
  const [place, setPlace] = useState<Place | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    setLoading(true);
    void api
      .place(placeId)
      .then(setPlace)
      .catch((error) => state.setNotice(error.message))
      .finally(() => setLoading(false));
  }, [placeId]);
  const discovery = state.discoveries.find((item) => item.place.id === placeId);
  const save = async () => {
    if (!state.exploration || !place) {
      state.setNotice("当前没有可用的探索会话，无法收藏该地点。");
      return;
    }
    await state.run(
      () =>
        api.saveDiscovery(
          state.exploration!.session_id,
          placeId,
          !discovery?.is_saved,
        ),
      (item) =>
        state.setDiscoveries(
          state.discoveries.some((old) => old.place.id === placeId)
            ? state.discoveries.map((old) => old.place.id === placeId ? item : old)
            : [...state.discoveries, item],
        ),
    );
  };
  const addToPlan = async () => {
    if (!place) return;
    if (!state.itinerary) {
      state.setNotice("请先在行程页面创建行程，再将地点加入候选方案。");
      navigate("/itinerary");
      return;
    }
    const itineraryId = state.itinerary.itinerary_id;
    const workflow = await state.run(
      async () => {
        const current = await api.itinerary(itineraryId);
        const history = await api.itineraryHistory(itineraryId);
        const pending = history.find((version) => version.status === "candidate");
        if (pending) {
          if (!pending.daily_plan?.length || pending.stops.some((stop) => stop.place_id === place.id)) {
            throw new Error("待确认候选没有可编辑日程，或该地点已经存在。请先返回行程页面检查候选。");
          }
          const days = pending.daily_plan.map((day, index) => ({
            date: day.date,
            theme: day.theme,
            overview: day.overview,
            notes: day.notes,
            stops: index === 0
              ? [...day.stops.map(({ place_id, arrival_time, visit_duration_min, notes }) => ({ place_id, arrival_time, visit_duration_min, notes })), {
                  place_id: place.id,
                  arrival_time: suggestedArrivalTime(day.stops),
                  visit_duration_min: 60,
                  notes: "从地点详情加入",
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
          discovery ? state.exploration?.session_id : undefined,
        );
      },
      (result) => {
        state.setWorkflow(result);
        state.setItinerary(result.current || state.itinerary);
        state.setCandidate(result.candidate || null);
      },
    );
    if (workflow) {
      if (state.exploration)
        await api
          .discoveries(state.exploration.session_id)
          .then(state.setDiscoveries)
          .catch(() => undefined);
      navigate("/itinerary");
    }
  };
  if (loading) return <div className="page-loading">正在读取地点资料…</div>;
  if (!place)
    return (
      <div className="page-loading">
        <p>地点不存在或无法读取。</p>
        <Link to="/explore" state={location.state}>返回探索</Link>
      </div>
    );
  return (
    <div className="workspace-page detail-page">
      <PageTitle
        eyebrow="地点详情"
        title={place.name}
        description={place.address || "该地点暂无地址信息。"}
        action={
          <Link className="button ghost" to="/explore" state={location.state}>
            <ArrowLeft size={16} />
            返回地图
          </Link>
        }
      />
      <div className="detail-layout">
        <div className="detail-main">
          <Card>
            <section className="place-detail-section">
              <h2>基本信息</h2>
              <div className="detail-facts">
                <div><span>分类</span><strong>{place.subcategory || place.category}</strong></div>
                {place.address && <div><span>地址</span><strong>{place.address}</strong></div>}
                <div><span>资料来源</span><strong>{place.source_name}</strong></div>
                <div><span>核验状态</span><strong>{place.verification_status}</strong></div>
              </div>
            </section>
            <section className="place-detail-section">
              <h2>地点知识</h2>
              <p className="small muted-text">当前地点记录未包含可验证的历史文化、开放时间或票价资料。</p>
            </section>
          </Card>
        </div>
        <aside className="detail-aside">
          <Card>
            <div className="detail-actions">
              {canAddToPlan && (
                <button
                  className="button primary"
                  disabled={!!state.candidate && !state.candidate.daily_plan?.length}
                  onClick={() => void addToPlan()}
                >
                  加入行程候选
                </button>
              )}
              <button
                className="button secondary"
                disabled={!state.exploration || loading}
                onClick={() => void save()}
              >
                <Bookmark size={16} />
                {discovery?.is_saved ? "取消收藏" : "收藏"}
              </button>
            </div>
            <p className="small muted-text">地点会先加入待确认候选，接受后才会更新活动行程。</p>
          </Card>
        </aside>
      </div>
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
