"""Acknowledged shutdown waits for workers before removing owned copies."""
from datetime import datetime,timezone
from threading import Event,RLock,Thread
import json
import sqlite3
import time

from report_files import atomic_write


class ShutdownController:
    def __init__(self,temporary,cancel,clean_cache,stop):
        self.temporary=temporary;self.cancel=cancel;self.clean_cache=clean_cache;self.stop=stop
        self.requested=Event();self.lock=RLock();self.thread=None;self.forced=False
        self.state={'phase':'running','message':'Temporary analysis copies are removed on acknowledged shutdown.'}

    def status(self,inventory=False):
        with self.lock:result=dict(self.state)
        if inventory and not self.temporary.cleaned:result.update(self.temporary.summary())
        return result

    def request(self,acknowledged,reason='application exit',force=False):
        """Start cleanup and shutdown. ``force`` (a termination request) stops the app even when the copies cannot be removed."""
        if acknowledged is not True:raise ValueError('Acknowledge deletion of temporary analysis copies before stopping. Originals, reports, decisions and completed exports are kept.')
        with self.lock:
            if force:self.forced=True
            # A run that has recorded 'error' only returns: it never sees this request, so start another.
            if self.thread and self.thread.is_alive() and self.state.get('phase')!='error':return self.status()
            self.requested.set();self.state.update(phase='stopping',message='Cancelling work and waiting for temporary files to close.')
            self.thread=Thread(target=self.run,args=(reason,),daemon=True);self.thread.start()
        return self.status()

    def run(self,reason):
        # Remove the copies first: on a full disk they are what frees space for everything after.
        try:
            self.cancel()
            if not self.temporary.wait_idle():raise RuntimeError('Work is still closing temporary files. Wait, then retry Stop and clean up.')
            summary=self.temporary.summary()
            self.temporary.cleanup()
        except Exception as error:
            with self.lock:
                if not self.forced:
                    self.state.update(phase='error',message='Cleanup did not finish: '+str(error)+'. The app remains open; retry cleanup.')
                    return
                self.state.update(phase='stopped',message='Cleanup did not finish: '+str(error)+'. The app is closing as the operating system asked. '
                                  'The remaining temporary copies are removed at the next start.')
            self.stop()
            return
        try:
            warnings=[]
            try:self.clean_cache()
            except (OSError,sqlite3.Error) as error:warnings.append('The MusicBrainz response cache was not cleared: '+str(error)+'.')
            message='Temporary analysis copies removed. Originals, reports, decisions and completed exports were kept.'
            record={**summary,'phase':'complete','message':message,'reason':reason,
                    'created':datetime.now(timezone.utc).isoformat(),'originals_modified':False,'warnings':warnings}
            try:atomic_write(self.temporary.base/'cleanup-last.json',json.dumps(record,indent=2))
            except OSError as error:warnings.append('cleanup-last.json could not be written: '+str(error)+'.')
            if warnings:record['message']=' '.join([message,*warnings])
            with self.lock:self.state=record
            time.sleep(.8)  # Let the local page observe successful cleanup before closing HTTP.
        finally:
            self.stop()  # The copies are gone; nothing else keeps the app open.
