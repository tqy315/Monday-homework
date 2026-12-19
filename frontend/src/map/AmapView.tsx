import { useEffect, useRef, useState } from "react";
import type {
  Coordinates,
  Place,
  RouteSegment,
  TrailPoint,
} from "../api/types";
import { api } from "../api/client";

type MapInstance = {
  setCenter(point: [number, number]): void;
  setZoom(zoom: number): void;
  setFitView(overlays: unknown[], immediately?: boolean, avoid?: boolean, maxZoom?: number, padding?: number[]): void;
  add(overlays: unknown[]): void;
  remove(overlays: unknown[]): void;
  destroy(): void;
  on(event: string, handler: (event: MapEvent) => void): void;
  off(event: string, handler: (event: MapEvent) => void): void;
};

type MapEvent = {
  lnglat?: { getLng(): number; getLat(): number };
  stopPropagation?: () => void;
  originEvent?: { stopPropagation?: () => void };
};

type AMapApi = {
  Map: new (
    element: HTMLElement,
    options: Record<string, unknown>,
  ) => MapInstance;
  Marker: new (options: Record<string, unknown>) => unknown;
  Polyline: new (options: Record<string, unknown>) => unknown;
  Circle: new (options: Record<string, unknown>) => unknown;
  Pixel: new (x: number, y: number) => unknown;
};

declare global {
  interface Window {
    AMap?: AMapApi;
    _AMapSecurityConfig?: { securityJsCode: string };
  }
}

let mapScript: Promise<AMapApi> | null = null;
function loadAmap(): Promise<AMapApi> {
  if (window.AMap) return Promise.resolve(window.AMap);
  if (mapScript) return mapScript;
  const key = import.meta.env.VITE_AMAP_JS_KEY;
  if (!key) return Promise.reject(new Error("浏览器地图未配置"));
  const securityCode = import.meta.env.VITE_AMAP_SECURITY_CODE;
  if (securityCode)
    window._AMapSecurityConfig = { securityJsCode: securityCode };
  mapScript = new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = `https://webapi.amap.com/maps?v=2.0&key=${encodeURIComponent(key)}`;
    script.async = true;
    script.onload = () =>
      window.AMap
        ? resolve(window.AMap)
        : reject(new Error("高德地图 SDK 加载失败"));
    script.onerror = () => reject(new Error("高德地图 SDK 网络加载失败"));
    document.head.appendChild(script);
  });
  return mapScript;
}

type Props = {
  places?: Place[];
  center?: Coordinates | null;
  current?: Coordinates | null;
  route?: RouteSegment[];
  trail?: TrailPoint[];
  geofence?: { point: Coordinates; radius_m: number } | null;
  onSelectPlace?: (place: Place) => void;
  onMapClick?: (point: Coordinates) => void;
  fitToContent?: boolean;
};

export function AmapView({
  places = [],
  center,
  current,
  route = [],
  trail = [],
  geofence,
  onSelectPlace,
  onMapClick,
  fitToContent = false,
}: Props) {
  const element = useRef<HTMLDivElement>(null);
  const map = useRef<MapInstance | null>(null);
  const overlays = useRef<unknown[]>([]);
  const onSelect = useRef(onSelectPlace);
  const onMapClickRef = useRef(onMapClick);
  const [status, setStatus] = useState(
    import.meta.env.VITE_AMAP_JS_KEY ? "loading" : "missing",
  );
  const [message, setMessage] = useState("");
  onSelect.current = onSelectPlace;
  onMapClickRef.current = onMapClick;

  useEffect(() => {
    let cancelled = false;
    loadAmap()
      .then(async (AMap) => {
        if (cancelled) return;
        if (!element.current) {
          setStatus("error");
          setMessage("地图容器尚未挂载，无法初始化地图。");
          return;
        }
        const initial = current || center;
        const centerPoint = initial
          ? initial.coordinate_system === "GCJ02"
            ? initial
            : (await api.convertCoordinates([initial], "GCJ02")).points[0]
          : {
              longitude: 112.9388,
              latitude: 28.2282,
              coordinate_system: "GCJ02" as const,
            };
        map.current = new AMap.Map(element.current, {
          zoom: 13,
          center: [centerPoint.longitude, centerPoint.latitude],
          viewMode: "2D",
          mapStyle: "amap://styles/normal",
        });
        setStatus("ready");
      })
      .catch((error: Error) => {
        if (!cancelled) {
          setStatus("error");
          setMessage(error.message);
        }
      });
    return () => {
      cancelled = true;
      map.current?.destroy();
      map.current = null;
    };
  }, []);

  useEffect(() => {
    if (status !== "ready" || !map.current) return;
    const handleMapClick = (event: MapEvent) => {
      const longitude = event.lnglat?.getLng();
      const latitude = event.lnglat?.getLat();
      if (typeof longitude !== "number" || typeof latitude !== "number") return;
      onMapClickRef.current?.({ longitude, latitude, coordinate_system: "GCJ02" });
    };
    map.current.on("click", handleMapClick);
    return () => map.current?.off("click", handleMapClick);
  }, [status]);

  useEffect(() => {
    if (status !== "ready" || !map.current || !window.AMap) return;
    const AMap = window.AMap;
    let cancelled = false;
    void (async () => {
      const inputs = [
        ...places.flatMap((place) =>
          place.coordinates ? [place.coordinates] : [],
        ),
        ...(current ? [current] : []),
        ...(geofence ? [geofence.point] : []),
        ...route.flatMap((segment) => segment.geometry || []),
        ...trail.map((point) => point.point),
      ];
      const toConvert = inputs.filter(
        (point) => point.coordinate_system !== "GCJ02",
      );
      let converted: Coordinates[] = [];
      if (toConvert.length) {
        const chunks = Array.from(
          { length: Math.ceil(toConvert.length / 500) },
          (_, index) => toConvert.slice(index * 500, (index + 1) * 500),
        );
        converted = (
          await Promise.all(
            chunks.map((chunk) => api.convertCoordinates(chunk, "GCJ02")),
          )
        ).flatMap((result) => result.points);
      }
      if (cancelled || !map.current) return;
      const convertedByInput = new Map<string, Coordinates>();
      toConvert.forEach((point, index) =>
        convertedByInput.set(
          `${point.coordinate_system}:${point.longitude}:${point.latitude}`,
          converted[index],
        ),
      );
      const mapPoint = (point: Coordinates): Coordinates =>
        point.coordinate_system === "GCJ02"
          ? point
          : convertedByInput.get(
              `${point.coordinate_system}:${point.longitude}:${point.latitude}`,
            ) || point;
      map.current.remove(overlays.current);
      const next: unknown[] = [];
      for (const place of places) {
        if (!place.coordinates) continue;
        const point = mapPoint(place.coordinates);
        const marker = new AMap.Marker({
          position: [point.longitude, point.latitude],
          title: place.name,
          label: { content: place.name, direction: "top" },
        }) as object & { on?: (name: string, cb: (event: MapEvent) => void) => void };
        marker.on?.("click", (event) => {
          event.stopPropagation?.();
          event.originEvent?.stopPropagation?.();
          onSelect.current?.(place);
        });
        next.push(marker);
      }
      if (current) {
        const point = mapPoint(current);
        next.push(
          new AMap.Marker({
            position: [point.longitude, point.latitude],
            title: current ? "客户端报告的当前位置" : "当前位置",
            content: '<div class="current-marker"></div>',
          }),
        );
      }
      for (const segment of route) {
        if (!segment.geometry || segment.geometry.length < 2) continue;
        next.push(
          new AMap.Polyline({
            path: segment.geometry.map((value) => {
              const point = mapPoint(value);
              return [point.longitude, point.latitude];
            }),
            strokeColor: segment.route_status === "completed" ? "#2e9a78" : "#6056e9",
            strokeWeight: 5,
            strokeOpacity: 0.88,
            lineJoin: "round",
            bubble: false,
          }),
        );
      }
      let continuous: [number, number][] = [];
      const flushTrail = () => {
        if (continuous.length > 1)
          next.push(
            new AMap.Polyline({
              path: continuous,
              strokeColor: "#2e9a78",
              strokeWeight: 4,
              strokeStyle: "dashed",
              strokeOpacity: 0.8,
              bubble: false,
            }),
          );
        continuous = [];
      };
      for (const trailPoint of trail) {
        if (trailPoint.is_discontinuity) flushTrail();
        const point = mapPoint(trailPoint.point);
        continuous.push([point.longitude, point.latitude]);
      }
      flushTrail();
      if (geofence) {
        const point = mapPoint(geofence.point);
        next.push(
          new AMap.Circle({
            center: [point.longitude, point.latitude],
            radius: geofence.radius_m,
            strokeColor: "#786df1",
            strokeOpacity: 0.75,
            fillColor: "#786df1",
            fillOpacity: 0.08,
            bubble: false,
          }),
        );
      }
      overlays.current = next;
      map.current.add(next);
      if (fitToContent && next.length) {
        map.current.setFitView(next, false, false, 18, [48, 48, 48, 48]);
      } else {
        const focus = current || center;
        if (!focus) return;
        const point = mapPoint(focus);
        map.current.setCenter([point.longitude, point.latitude]);
      }
    })().catch((error: Error) => setMessage(error.message));
    return () => {
      cancelled = true;
    };
  }, [status, places, center, current, route, trail, geofence, fitToContent]);

  return (
    <>
      <div className="map-canvas" ref={element} aria-label="高德互动地图" />
      {status !== "ready" && (
        <div className="map-empty" role={status === "error" ? "alert" : "status"}>
          <div className="map-empty-icon">⌖</div>
          <strong>
            {status === "loading"
              ? "正在连接地图"
              : status === "missing"
                ? "地图尚未配置"
                : "地图暂不可用"}
          </strong>
          <p>
            {status === "missing"
              ? "配置 VITE_AMAP_JS_KEY 后可显示交互地图。当前坐标与路线数据仍来自后端。"
              : message || "正在加载高德地图服务。"}
          </p>
          {status === "error" && (
            <small>请检查浏览器地图 Key、域名白名单与网络连接。</small>
          )}
        </div>
      )}
    </>
  );
}
