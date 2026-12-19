import { useEffect, useState } from "react";
import { Clock3, Footprints, MapPin, Route as RouteIcon } from "lucide-react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { Itinerary, Place } from "../api/types";
import { AmapView } from "../map/AmapView";
import { Card, EmptyState, PageTitle, StatusPill } from "../components/Layout";
import { useCityQuest } from "../App";

export function RoutePage() {
  const state = useCityQuest();
  const [places, setPlaces] = useState<Place[]>([]);
  const itinerary = state.itinerary;
  const cityId = itinerary?.planning_request?.destination_city_id || "changsha";
  useEffect(() => {
    void state.refresh().catch(() => undefined);
  }, []);
  useEffect(() => {
    if (!state.itinerary) return;
    const itineraryId = state.itinerary.itinerary_id;
    void Promise.all([api.itinerary(itineraryId), api.itineraryHistory(itineraryId)])
      .then(([current, history]) => {
        state.setItinerary(current);
        state.setCandidate(history.find((version) => version.status === "candidate") || null);
      })
      .catch(() => undefined);
  }, [state.itinerary?.itinerary_id]);
  useEffect(() => {
    if (!itinerary) return;
    void api.listPlaces(cityId).then(setPlaces).catch(() => undefined);
  }, [itinerary?.itinerary_id, cityId]);
  const routePlaceIds = new Set(itinerary?.stops.map((stop) => stop.place_id) || []);
  const routePlaces = places.filter((place) => routePlaceIds.has(place.id));
  const name = (id: string) =>
    places.find((place) => place.id === id)?.name ||
    itinerary?.stops.find((stop) => stop.place_id === id)?.place_name ||
    "地点资料暂缺";
  const distance =
    itinerary?.route_segments.reduce(
      (sum, route) => sum + (route.distance_m || 0),
      0,
    ) || 0;
  const duration =
    itinerary?.route_segments.reduce(
      (sum, route) => sum + (route.duration_s || 0),
      0,
    ) || 0;
  const knownDistanceSegments = itinerary?.route_segments.filter((route) => route.distance_m != null).length || 0;
  const knownDurationSegments = itinerary?.route_segments.filter((route) => route.duration_s != null).length || 0;
  const distanceText = knownDistanceSegments
    ? `${knownDistanceSegments < (itinerary?.route_segments.length || 0) ? "部分数据 · " : ""}${(distance / 1000).toFixed(1)} km`
    : "尚未获取路线数据";
  const durationText = knownDurationSegments
    ? `${knownDurationSegments < (itinerary?.route_segments.length || 0) ? "部分数据 · " : ""}${Math.round(duration / 60)} 分钟`
    : "尚未获取路线数据";
  const coloredRoute = itinerary
    ? colorRoutesByStopStatus(itinerary.route_segments, itinerary.stops)
    : [];
  return (
    <div className="workspace-page">
      <PageTitle
        eyebrow="活动版本导航"
        title="路线与导航"
        description="地图仅绘制后端 Provider 返回且具有有效几何的步行路线。"
        action={
          itinerary && (
            <StatusPill kind="success">
              活动版本 #{itinerary.version_number}
            </StatusPill>
          )
        }
      />
      {!itinerary ? (
        <Card>
          <EmptyState
            title="尚无活动行程"
            detail="先搜索并明确选择地点，创建行程后即可查看路线。"
          />
          <Link className="button primary" to="/itinerary">
            规划行程
          </Link>
        </Card>
      ) : (
        <div className="route-layout">
          <aside className="route-sidebar">
            <Card>
              <div className="route-stats">
                <div>
                  <RouteIcon size={17} />
                  <span>总距离</span>
                  <strong>
                    {distanceText}
                  </strong>
                </div>
                <div>
                  <Clock3 size={17} />
                  <span>预计步行</span>
                  <strong>
                    {durationText}
                  </strong>
                </div>
              </div>
              <div className="route-provider-note">
                {itinerary.route_segments.length
                  ? "路线数据来自活动行程版本"
                  : "活动版本没有路线数据。未使用直线替代步行路线。"}
              </div>
              <div className="timeline route-timeline">
                {itinerary.stops.map((stop, index) => (
                  <div className="timeline-stop" key={stop.place_id}>
                    <div className={`timeline-index ${stop.status}`}>
                      {index + 1}
                    </div>
                    <div className="timeline-copy">
                      <Link to={`/places/${stop.place_id}`}>
                        <strong>{name(stop.place_id)}</strong>
                      </Link>
                      <small>
                        {stop.status}
                        {stop.is_locked ? " · 已锁定" : ""}
                      </small>
                    </div>
                  </div>
                ))}
              </div>
              {itinerary.route_segments.map((segment, index) => (
                <div
                  className={`route-leg ${coloredRoute[index]?.route_status || "upcoming"}`}
                  key={`${segment.from_place_id}-${segment.to_place_id}`}
                >
                  <Footprints size={15} />
                  <span>第 {index + 1} 段</span>
                  <strong>
                    {segment.distance_m != null
                      ? `${(segment.distance_m / 1000).toFixed(1)} km`
                      : "尚未获取路线距离"}
                  </strong>
                  <small>
                    {coloredRoute[index]?.route_status === "completed" ? "已完成路线 · " : "未完成路线 · "}
                    {segment.duration_s != null
                      ? `${Math.round(segment.duration_s / 60)} 分钟`
                      : "尚未获取路线耗时"}
                  </small>
                  {segment.is_mock && (
                    <StatusPill kind="mock">Mock 路线</StatusPill>
                  )}
                </div>
              ))}
            </Card>
            <Link className="button secondary full-width" to="/itinerary">
              管理候选和版本
            </Link>
          </aside>
          <section className="card route-map">
            <div className="map-panel-head">
              <div>
                <strong>活动路线地图</strong>
                <span>候选路线在接受前不会显示为活动路线</span>
              </div>
              <MapPin size={17} />
            </div>
            <div className="route-legend" aria-label="路线状态图例">
              <span><i className="route-legend-swatch completed" />已完成路线</span>
              <span><i className="route-legend-swatch upcoming" />未完成路线</span>
            </div>
            <AmapView
              places={routePlaces}
              route={coloredRoute}
              fitToContent
            />
          </section>
        </div>
      )}
    </div>
  );
}

function colorRoutesByStopStatus(
  route: Itinerary["route_segments"],
  stops: Itinerary["stops"],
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
