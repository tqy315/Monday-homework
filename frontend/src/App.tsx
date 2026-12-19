import { createContext, useContext, useEffect, useMemo, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import type {
  Discovery,
  Exploration,
  Itinerary,
  Place,
  TrailPoint,
  WorkflowResult,
} from "./api/types";
import { api, ApiError } from "./api/client";
import { Layout } from "./components/Layout";
import { HomePage } from "./pages/HomePage";
import { ExplorePage } from "./pages/ExplorePage";
import { AgentsPage } from "./pages/AgentsPage";
import { PlacePage } from "./pages/PlacePage";
import { ItineraryPage } from "./pages/ItineraryPage";
import { RoutePage } from "./pages/RoutePage";
import { MovementPage } from "./pages/MovementPage";
import { GuidePage } from "./pages/GuidePage";
import { CollectionPage } from "./pages/CollectionPage";
import {
  clearLatestWorkflow,
  hydrateWorkflowSnapshot,
  loadLatestWorkflow,
  refreshRestoredCandidateStatus,
  saveLatestWorkflow,
  type WorkflowSnapshotSource,
} from "./state/workflowSnapshot";
import "./styles.css";

type AppState = {
  exploration: Exploration | null;
  setExploration: (value: Exploration | null) => void;
  itinerary: Itinerary | null;
  setItinerary: (value: Itinerary | null) => void;
  discoveries: Discovery[];
  setDiscoveries: (value: Discovery[]) => void;
  places: Place[];
  setPlaces: (value: Place[]) => void;
  trail: TrailPoint[];
  setTrail: (value: TrailPoint[]) => void;
  candidate: Itinerary | null;
  setCandidate: (value: Itinerary | null) => void;
  workflow: WorkflowResult | null;
  setWorkflow: (value: WorkflowResult | null) => void;
  workflowSource: WorkflowSnapshotSource | null;
  clearWorkflow: () => void;
  notice: string;
  setNotice: (value: string) => void;
  run: <T>(
    operation: () => Promise<T>,
    success?: (value: T) => void,
  ) => Promise<T | null>;
  refresh: () => Promise<void>;
};
const Context = createContext<AppState | null>(null);
export const useCityQuest = () => {
  const value = useContext(Context);
  if (!value) throw new Error("City Quest context is not available");
  return value;
};

function Workspace() {
  const [exploration, setExplorationState] = useState<Exploration | null>(
    () => {
      const value = localStorage.getItem("cq.exploration");
      return value ? (JSON.parse(value) as Exploration) : null;
    },
  );
  const [itinerary, setItineraryState] = useState<Itinerary | null>(() => {
    const value = localStorage.getItem("cq.itinerary");
    return value ? (JSON.parse(value) as Itinerary) : null;
  });
  const [discoveries, setDiscoveries] = useState<Discovery[]>([]);
  const [places, setPlaces] = useState<Place[]>([]);
  const [trail, setTrail] = useState<TrailPoint[]>([]);
  const [candidate, setCandidate] = useState<Itinerary | null>(null);
  const [workflowSnapshotLoad] = useState(loadLatestWorkflow);
  const [workflow, setWorkflowState] = useState<WorkflowResult | null>(() =>
    workflowSnapshotLoad.snapshot ? hydrateWorkflowSnapshot(workflowSnapshotLoad.snapshot) : null,
  );
  const [workflowSource, setWorkflowSource] = useState<WorkflowSnapshotSource | null>(
    workflowSnapshotLoad.snapshot ? "restored" : null,
  );
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (workflowSnapshotLoad.error) {
      setNotice("上次工作流展示快照无法读取，已安全忽略；当前页面仍可正常使用。");
    }
  }, [workflowSnapshotLoad.error]);
  const setWorkflow = (value: WorkflowResult | null) => {
    setWorkflowState(value);
    setWorkflowSource(value ? "live" : null);
    try {
      if (value) saveLatestWorkflow(value);
      else clearLatestWorkflow();
    } catch {
      setNotice("工作流已完成，但浏览器无法保存本地展示快照。");
    }
  };
  const clearWorkflow = () => {
    setWorkflowState(null);
    setWorkflowSource(null);
    try {
      clearLatestWorkflow();
      setNotice("");
    } catch {
      setNotice("无法清除浏览器中的工作流快照。");
    }
  };
  const setExploration = (value: Exploration | null) => {
    setExplorationState(value);
    value
      ? localStorage.setItem("cq.exploration", JSON.stringify(value))
      : localStorage.removeItem("cq.exploration");
  };
  const setItinerary = (value: Itinerary | null) => {
    setItineraryState(value);
    value
      ? localStorage.setItem("cq.itinerary", JSON.stringify(value))
      : localStorage.removeItem("cq.itinerary");
  };
  const run = async <T,>(
    operation: () => Promise<T>,
    success?: (value: T) => void,
  ): Promise<T | null> => {
    try {
      const result = await operation();
      success?.(result);
      setNotice("");
      return result;
    } catch (error) {
      const message = error instanceof ApiError
        ? friendlyApiError(error)
        : "操作失败，请稍后重试。";
      if (error instanceof ApiError && error.code === "itinerary_conflict") {
        await refresh().catch(() => undefined);
        setNotice("页面版本较旧，已加载最新行程。请检查待确认候选后再操作。");
        return null;
      }
      setNotice(
        message,
      );
      return null;
    }
  };
  const refresh = async () => {
    if (exploration) {
      const [fresh, found, points] = await Promise.all([
        api.exploration(exploration.session_id),
        api.discoveries(exploration.session_id),
        api.trail(exploration.session_id),
      ]);
      setExploration(fresh);
      setDiscoveries(found);
      setTrail(points);
      const snapshotItineraryId = workflow?.workflow.snapshot_itinerary_id;
      const itineraryId = fresh.itinerary_id || itinerary?.itinerary_id || (
        workflowSource === "restored" && typeof snapshotItineraryId === "string"
          ? snapshotItineraryId
          : null
      );
      if (itineraryId) {
        const [current, history] = await Promise.all([
          api.itinerary(itineraryId),
          api.itineraryHistory(itineraryId),
        ]);
        setItinerary(current);
        setCandidate(
          history.find((version) => version.status === "candidate") || null,
        );
        if (workflow && workflowSource === "restored") {
          setWorkflowState(refreshRestoredCandidateStatus(workflow, current, history));
        }
      }
    } else if (itinerary) {
      const [current, history] = await Promise.all([
        api.itinerary(itinerary.itinerary_id),
        api.itineraryHistory(itinerary.itinerary_id),
      ]);
      setItinerary(current);
      setCandidate(history.find((version) => version.status === "candidate") || null);
      if (workflow && workflowSource === "restored") {
        setWorkflowState(refreshRestoredCandidateStatus(workflow, current, history));
      }
    } else if (workflowSource === "restored" && typeof workflow?.workflow.snapshot_itinerary_id === "string") {
      const itineraryId = workflow.workflow.snapshot_itinerary_id;
      const [current, history] = await Promise.all([
        api.itinerary(itineraryId),
        api.itineraryHistory(itineraryId),
      ]);
      setItinerary(current);
      setCandidate(history.find((version) => version.status === "candidate") || null);
      setWorkflowState(refreshRestoredCandidateStatus(workflow, current, history));
    } else {
      setPlaces(await api.listPlaces());
    }
  };
  useEffect(() => {
    void refresh().catch(() => undefined);
  }, []);
  const value = useMemo(
    () => ({
      exploration,
      setExploration,
      itinerary,
      setItinerary,
      discoveries,
      setDiscoveries,
      places,
      setPlaces,
      trail,
      setTrail,
      candidate,
      setCandidate,
      workflow,
      setWorkflow,
      workflowSource,
      clearWorkflow,
      notice,
      setNotice,
      run,
      refresh,
    }),
    [
      exploration,
      itinerary,
      discoveries,
      places,
      trail,
      candidate,
      workflow,
      workflowSource,
      notice,
    ],
  );
  return (
    <Context.Provider value={value}>
      {notice && (
        <div className="global-notice" role="status">
          <span>{notice}</span>
          <button onClick={() => setNotice("")}>关闭</button>
        </div>
      )}
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<HomePage />} />
          <Route path="explore" element={<ExplorePage />} />
          <Route path="agents" element={<AgentsPage />} />
          <Route path="places/:placeId" element={<PlacePage />} />
          <Route path="itinerary" element={<ItineraryPage />} />
          <Route path="route" element={<RoutePage />} />
          <Route path="movement" element={<MovementPage />} />
          <Route path="guide" element={<GuidePage />} />
          <Route path="collection" element={<CollectionPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </Context.Provider>
  );
}

function friendlyApiError(error: ApiError): string {
  if (error.code === "rate_limited") {
    return "路线服务配额暂时不可用，地点尚未加入候选行程。";
  }
  if (error.code === "provider_unavailable" || error.code === "provider_timeout") {
    return "路线服务暂时不可用，地点尚未加入候选行程。";
  }
  if (error.code === "provider_not_configured") {
    return `${error.message}（Provider 未配置）`;
  }
  if (error.code === "network_error") {
    return "网络请求未能完成，请检查服务连接或浏览器跨域配置。";
  }
  return error.message;
}

export default function App() {
  return (
    <BrowserRouter>
      <Workspace />
    </BrowserRouter>
  );
}
