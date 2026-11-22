import { useState } from "react";
import type { FloorMap } from "../lib/types";

const label = (destination: string) =>
  destination.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());

/**
 * The map arrives as its own stream event, the moment the navigation tool runs
 * — before the model has written the route. So it renders immediately and the
 * description streams in beneath it.
 */
export function FloorMapCard({ map }: { map: FloorMap }) {
  const [failed, setFailed] = useState(false);
  const name = label(map.destination);

  if (failed) {
    return (
      <figure className="map map--failed">
        <figcaption>
          Floor map for {name} could not be loaded. The API's
          <code> PUBLIC_API_BASE_URL </code> may not be reachable from this browser.
        </figcaption>
      </figure>
    );
  }

  return (
    <figure className="map">
      <img
        src={map.url}
        alt={`Office floor plan with ${name} highlighted`}
        loading="lazy"
        onError={() => setFailed(true)}
      />
      <figcaption>{name}</figcaption>
    </figure>
  );
}
