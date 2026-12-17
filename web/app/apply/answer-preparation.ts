import { useEffect, useRef, useState } from 'react';
import { api } from '../api';

type Status = 'queued' | 'complete';

export function useAnswerPreparation(finderId?: number) {
  const request = useRef<{ id: number; response: Promise<{status: Status}> }>(undefined);
  const [result, setResult] = useState<{ id: number; status: Status | 'failed' }>();

  useEffect(() => {
    if (finderId == null) return;
    if (request.current?.id !== finderId) {
      request.current = {id: finderId, response: api(`/apply-deck/${finderId}/draft-answers`, {method:'POST'})};
    }
    let active = true;
    request.current.response.then(
      ({status}) => { if (active) setResult({id:finderId, status}); },
      () => { if (active) setResult({id:finderId, status:'failed'}); },
    );
    return () => { active = false; };
  }, [finderId]);

  return result?.id === finderId ? result?.status : undefined;
}
