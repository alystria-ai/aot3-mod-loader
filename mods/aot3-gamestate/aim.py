"""Where the player looks: one direction (yaw) from the player's facing and the camera, whichever the player turned last.

Live round L10 (9 Dec 2026, Trost wall) showed why neither source alone is right:
  - the player character turns to face the walking direction (unit facing, +0x80), and the camera never follows that turn in
    town: it only moves with the player. A player who walks toward Pixis faces Pixis while the camera still looks the old way.
  - the mouse turns the camera (about 0.04 degrees a count, limited to about 20 degrees in town) and the character stays put.
So the answer is the source that changed last, as the player just turned it. When both turned within TIE_S of each other
(flying in battle, where the camera follows the heading) the camera wins, it is what the player looks through. With no camera
reading the answer is the facing. With neither source ever turned yet and a camera, the camera.

Pure Python, no game access: Game State feeds it a facing and a camera yaw every pass.
"""
TURN_FACING_DEG = 2.0     # the character turned when its facing moved this far from the last accepted facing
TURN_CAMERA_DEG = 1.0     # the camera turned when its yaw moved this far from the last accepted yaw
TIE_S = 0.5
LEAD_DEG = 5.0            # camera_leads: the camera must have swung this far since the body last turned. A mouse nudge of 1 to 4 degrees
                          # (25 to 100 counts) is not a look at somebody else. Two people 1 m apart at 8 m are 7 degrees apart, closer
                          # ones far more, so a real look at the other person is past it


def wrap(d):
    return (d + 180.0) % 360.0 - 180.0


class AimTracker:
    def __init__(self):
        self.facing = None
        self.camera = None
        self.facing_turned = None    # time of the last turn, None when none was seen yet
        self.camera_turned = None
        self.camera_ref = None       # the camera yaw when it was first seen or the body last turned: camera_leads measures from here

    def reset(self):
        self.__init__()

    def camera_leads(self):
        """True when the player turned the camera on purpose (mouse or stick) since the body last turned: the camera swung at least
        LEAD_DEG from where it was at the first sight or at the last body turn. F6 uses this to look at the camera first.
        False for a camera that was only seen, after the body turned, and for a small nudge of the mouse. In town the camera never
        follows the body, so after a walk it can point well away from the person the body faces, and a 1 degree nudge must not hand
        F6 to whoever the camera happens to look at (live round J11). A body turn in the same pass as a camera turn (a load, a
        cutscene cut, flying where the camera follows the heading) starts the measure afresh, so those never lead by themselves."""
        if self.camera_turned is None or self.camera is None or self.camera_ref is None:
            return False
        return abs(wrap(self.camera - self.camera_ref)) >= LEAD_DEG

    def update(self, now, facing_deg, camera_deg):
        """Returns (yaw_deg, source) with source "camera" or "player", or (None, None) when there is no reading at all."""
        body_turned = False
        if facing_deg is not None:
            if self.facing is None:
                self.facing = facing_deg
            elif abs(wrap(facing_deg - self.facing)) >= TURN_FACING_DEG:
                self.facing, self.facing_turned = facing_deg, now
                body_turned = True
        else:
            self.facing = None
        if camera_deg is not None:
            if self.camera is None:
                self.camera = self.camera_ref = camera_deg       # first sight is not a turn
            elif abs(wrap(camera_deg - self.camera)) >= TURN_CAMERA_DEG:
                self.camera, self.camera_turned = camera_deg, now
        else:
            self.camera = None
            self.camera_turned = None
            self.camera_ref = None
        if body_turned and self.camera is not None:
            self.camera_ref = self.camera      # after this pass's camera reading, so a jump of both together is no lead
        if camera_deg is None:
            return (facing_deg, "player") if facing_deg is not None else (None, None)
        if facing_deg is None:
            return camera_deg, "camera"
        if self.facing_turned is not None and (self.camera_turned is None or self.facing_turned > self.camera_turned + TIE_S):
            return facing_deg, "player"
        return camera_deg, "camera"
