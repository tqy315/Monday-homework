import { useEffect, useState } from "react";
import { Bookmark, MapPin } from "lucide-react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { Card, EmptyState, PageTitle, StatusPill } from "../components/Layout";
import { useCityQuest } from "../App";

export function CollectionPage() {
  const state = useCityQuest();
  const [saved, setSaved] = useState<Awaited<ReturnType<typeof api.discoveries>>>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [savingPlaceId, setSavingPlaceId] = useState<string | null>(null);
  useEffect(() => {
    if (!state.exploration) {
      setSaved([]);
      setLoadError("");
      return;
    }
    let active = true;
    setSaved([]);
    setLoadError("");
    setLoading(true);
    void api.discoveries(state.exploration.session_id, "saved")
      .then((items) => {
        if (active) setSaved(items.filter((item) => item.is_saved));
      })
      .catch(() => {
        if (active) setLoadError("收藏暂时无法加载，请稍后重试。");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [state.exploration?.session_id]);
  const toggleSaved = async (placeId: string) => {
    if (!state.exploration || savingPlaceId) return;
    const item = saved.find((candidate) => candidate.place.id === placeId);
    if (!item) return;
    setSavingPlaceId(placeId);
    const updated = await state.run(() =>
      api.saveDiscovery(state.exploration!.session_id, placeId, false),
    );
    if (updated) {
      state.setDiscoveries(state.discoveries.map((candidate) =>
        candidate.place.id === placeId ? updated : candidate,
      ));
      setSaved((current) => current.filter((candidate) => candidate.place.id !== placeId));
    }
    setSavingPlaceId(null);
  };
  return (
    <div className="workspace-page">
      <PageTitle
        eyebrow="收藏"
        title="我的收藏"
        description="已收藏的地点"
        action={
          state.exploration && (
            <StatusPill
              kind={
                state.exploration.mode === "teacher_demo" ? "mock" : "neutral"
              }
            >
              {state.exploration.mode === "teacher_demo"
                ? "Demo 会话"
                : "Normal 会话"}
            </StatusPill>
          )
        }
      />
      <Card className="collection-card">
        {!state.exploration ? (
          <EmptyState
            title="没有活动探索会话"
            detail="开始位置探索后，附近发现和收藏地点会显示在此处。"
          />
        ) : loadError ? (
          <p className="inline-status" role="alert">{loadError}</p>
        ) : loading ? (
          <p className="inline-status" role="status">正在读取收藏…</p>
        ) : !saved.length ? (
          <EmptyState
            title="尚无收藏"
            detail="收藏地点后会显示在这里。"
          />
        ) : (
          <div className="collection-list">
            {saved.map((item) => (
              <div className="collection-item" key={item.place.id}>
                <div className="collection-thumb">
                  <MapPin size={20} />
                </div>
                <div className="collection-info">
                  <Link to={`/places/${item.place.id}`}>
                    <strong>{item.place.name}</strong>
                  </Link>
                  <small>
                    {item.place.subcategory || item.place.category} ·{" "}
                    {item.place.address || "暂无地址"}
                  </small>
                  <small>
                    发现来源：{item.discovery_source} ·{" "}
                    {new Date(item.discovered_at).toLocaleString()}
                  </small>
                </div>
                <div className="collection-actions">
                  <Link
                    className="button ghost compact"
                    to={`/places/${item.place.id}`}
                  >
                    查看详情
                  </Link>
                  <button
                    className="icon-button"
                    title="取消收藏"
                    aria-label={`取消收藏 ${item.place.name}`}
                    disabled={savingPlaceId === item.place.id}
                    onClick={() => void toggleSaved(item.place.id)}
                  >
                    <Bookmark size={17} fill="currentColor" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}
