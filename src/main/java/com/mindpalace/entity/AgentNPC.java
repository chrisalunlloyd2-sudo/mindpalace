package com.mindpalace.entity;

import com.mindpalace.agent.KVTree;
import com.mindpalace.agent.KnowledgeGraph;
import com.mindpalace.agent.BehaviorTree;
import com.mindpalace.agent.OllamaClient;
import com.mindpalace.agent.ModelConfig;
import com.mindpalace.avatar.AvatarDescriptor;
import com.mindpalace.world.Room;
import com.mindpalace.world.Book;
import com.mindpalace.world.TodoCrystal;
import com.mindpalace.world.WorldBuilder;
import com.mindpalace.world.Hallway;
import org.joml.Vector3f;

import java.util.*;

/**
 * An agent NPC — a coding agent with a body and behaviors.
 *
 * Explorer (tool agent): walks into rooms it wants to refactor, reads books
 *   (files), places new books (generated code), carries TODO crystals.
 * Critic (critic agent): patrols, marks rooms with risk, adds warning glyphs.
 *
 * Behavior is driven by its KVTree (what it notices/does) and KnowledgeGraph
 * (where it walks). Deterministic per role via seeded RNG.
 */
public class AgentNPC {
    public enum Role { EXPLORER, CRITIC }
    public enum State { IDLE, WALKING, READING, PLACING, CARRYING, MARKING, GOSSIPING }
    public enum Sex { MALE, FEMALE }

    private final String name;
    private final Role role;
    private final Sex sex;
    private final KVTree kv;
    private final KnowledgeGraph kg;
    private final Random rand;
    private BehaviorTree brain;   // real SLM brain (phi3:mini / tinyllama:1.1b)
    private float decisionCooldown; // throttle SLM calls

    private Vector3f position;
    private Vector3f target;
    private Vector3f facing = new Vector3f(0, 0, 1); // movement direction (for body orientation)
    private State state = State.IDLE;
    private float stateTimer;
    private float speed = 2.5f;

    // H13b wall collision (step 60): mirrors Player.collide() corridor clamp.
    // NPCs spawn at (0,1,0) = corridor center; rooms are Enter-to-teleport for
    // the player, so NPC walls = hallway bounds. Walk targets project onto the
    // door line so a clamped NPC still genuinely arrives (roles stay live).
    private static final float NPC_RADIUS = 0.3f;
    private List<Hallway> hallways;

    private Room currentRoom;
    private Book currentBook;
    private TodoCrystal carriedCrystal;
    private final List<String> gossipLog = new ArrayList<>();

    // Visual
    private float bobPhase;
    private AvatarDescriptor avatar;   // optional dressing-room avatar (null = hardcoded sex dims)

    public AgentNPC(String name, Role role, long seed, KnowledgeGraph kg) {
        this.name = name;
        this.role = role;
        // Explorer = the sexy Cortana female, Critic = the male (deterministic).
        this.sex = (role == Role.EXPLORER) ? Sex.FEMALE : Sex.MALE;
        this.kv = new KVTree(role.name(), seed);
        this.kg = kg;
        this.rand = new Random(seed);
        this.position = new Vector3f(0, 1.0f, 0);
        this.target = new Vector3f(position);
    }

    /** Attach a real SLM brain, gated by the shared model scheduler. */
    public void attachBrain(OllamaClient ollama, com.mindpalace.agent.ModelScheduler scheduler) {
        String model = role == Role.EXPLORER
            ? com.mindpalace.agent.ModelConfig.TOOL_MODEL
            : com.mindpalace.agent.ModelConfig.CRITIC_MODEL;
        this.brain = new BehaviorTree(ollama, model, name, scheduler);
    }

    public void update(float dt, List<Room> rooms, List<Hallway> hallways) {
        this.hallways = hallways;
        stateTimer -= dt;
        decisionCooldown -= dt;  // track REAL time, not per-decision ticks

        // Move toward target
        if (state == State.WALKING || state == State.CARRYING) {
            Vector3f to = new Vector3f(target).sub(position);
            float dist = to.length();
            if (dist < 0.3f) {
                arrive(rooms);
            } else {
                to.normalize();
                // Track facing (horizontal only) so the body orients to movement
                facing.set(to.x, 0, to.z).normalize();
                to.mul(speed * dt);
                position.add(to);
                clampToCorridor();   // H13b: NPCs respect hallway walls (step 60)
                bobPhase += dt * 8f;
            }
        }

        // State machine timeout → decide next action
        if (stateTimer <= 0) {
            decide(rooms);
        }
    }

    /** H13b (step 60): corridor-only clamp, mirrors Player.collide(). NPCs
     *  spawn at (0,1,0) = corridor center and never legally enter rooms, so
     *  the walls for an NPC are the hallway bounds themselves. */
    private void clampToCorridor() {
        Hallway hall = hallwayHere();
        if (hall == null) return;
        float hw = WorldBuilder.HALLWAY_WIDTH / 2f - 0.1f;
        float r = NPC_RADIUS;
        if (position.x < -hw + r) position.x = -hw + r;
        if (position.x > hw - r) position.x = hw - r;
        position.z = Math.max(hall.getStart().z + r, Math.min(hall.getEnd().z - r, position.z));
    }

    /** #467: the hallway under this body, by nearest floor height. The old test could match no hallway at all, and
     *  the clamp then threw the bot to z = -55, outside the building. Null only before the world has hallways. */
    private Hallway hallwayHere() {
        Hallway best = null;
        float bestGap = Float.MAX_VALUE;
        if (hallways != null) for (Hallway h : hallways) {
            float gap = Math.abs(position.y - 1.0f - h.getStart().y); // a body's position is 1.0 above its floor
            if (gap < bestGap) { best = h; bestGap = gap; }
        }
        return best;
    }

    /** #467: head for a room's door. False when it can't be walked to: floors connect only by teleporter, which
     *  bots don't use, and walking to an upstairs room meant pushing against the end wall of this floor. */
    private boolean walkTo(Room dest) {
        if (dest == null || dest.getRoomCenter() == null) return false;
        Hallway here = hallwayHere();
        if (here != null && dest.getFloor() != here.getFloor()) return false;
        currentRoom = dest;
        target = new Vector3f(dest.getRoomCenter());
        target.y = position.y;
        projectToDoorLine(dest.getDoorPosition()); // H13b door-line target (step 60)
        state = State.WALKING;
        stateTimer = position.distance(target) / speed + 1f; // a flat 8 s covered 20 units of a 46-unit hallway
        return true;
    }

    /** #467: put this bot on the corridor side of a room's door, on that room's floor. */
    public void standAtDoor(Room room) {
        if (room == null || room.getDoorPosition() == null) return;
        projectToDoorLine(room.getDoorPosition());
        stand(target);
    }

    /** Stand still at p until the next decision. */
    protected void stand(Vector3f p) {
        setPosition(p);
        target = new Vector3f(p);
        state = State.IDLE;
        stateTimer = 0f;
        bobPhase = 0f;
    }

    /** Project the walk target onto the corridor-side door line so a clamped
     *  NPC can actually reach it: dist < 0.3f fires arrive() naturally and the
     *  role-actions (READING/MARKING) stay live. doorX sits ON the wall plane
     *  (+/-HALLWAY_WIDTH/2) but the clamp line is 0.4 units inside, so the
     *  projection moves BOTH axes, landing the target exactly where a
     *  wall-respecting NPC can stand. */
    private void projectToDoorLine(Vector3f door) {
        if (door == null || target == null) return;
        float hw = WorldBuilder.HALLWAY_WIDTH / 2f - 0.1f;
        float r = NPC_RADIUS;
        float px = door.x;
        if (px > hw) px = hw - r;
        else if (px < -hw) px = -hw + r;
        target.set(px, door.y, door.z); // a door sits 1.0 above its own floor
    }

    private void arrive(List<Room> rooms) {
        // Reached a room — do the role-specific thing
        if (currentRoom != null) {
            if (role == Role.EXPLORER) {
                // Snapshot once: a concurrent book removal could throw between
                // isEmpty / size / get calls on the live list (issue #12)
                java.util.List<com.mindpalace.world.Book> booksSnap = new java.util.ArrayList<>(currentRoom.getBooks());
                if (kv.roll("curiosity") && !booksSnap.isEmpty()) {
                    currentBook = booksSnap.get(rand.nextInt(booksSnap.size()));
                    state = State.READING;
                    stateTimer = 2f + rand.nextFloat() * 3f;
                    return;
                }
            } else {
                // Critic marks the room with a risk symbol
                state = State.MARKING;
                stateTimer = 1.5f;
                return;
            }
        }
        state = State.IDLE;
        stateTimer = 1f + rand.nextFloat() * 2f;
    }

    private void decide(List<Room> rooms) {
        if (rooms.isEmpty()) { state = State.IDLE; stateTimer = 2f; return; }

        // Consult the real SLM brain (throttled to 5-min pacing) — overrides KV/KG
        if (brain != null && decisionCooldown <= 0 && !brain.isDecisionPending()) {
            decisionCooldown = 300f; // ask every ~5 minutes (matches scheduler spacing)
            String ctx = buildBrainContext();
            brain.requestDecision(ctx, action -> applyAction(action, rooms));
            // Keep current behavior while waiting; the callback will redirect
        }

        // Gossip: occasionally emit a line (driven by KV gossip)
        if (kv.roll("gossip") && !gossipLog.isEmpty()) {
            state = State.GOSSIPING;
            stateTimer = 1f;
            return;
        }

        // Deterministic fallback: pick a destination using the KG
        if (!walkTo(pickDestination(rooms))) {
            state = State.IDLE;
            stateTimer = 2f;
        }
    }

    /** Build a compact context string for the SLM to reason over. */
    private String buildBrainContext() {
        StringBuilder sb = new StringBuilder();
        sb.append("Role: ").append(role).append("\n");
        if (currentRoom != null) {
            sb.append("In room: ").append(currentRoom.getRepoName())
              .append(" (").append(currentRoom.getBooks().size()).append(" books)\n");
        }
        if (currentBook != null) {
            sb.append("Reading: ").append(currentBook.getFilename()).append("\n");
        }
        if (carriedCrystal != null) {
            sb.append("Carrying TODO crystal: ").append(carriedCrystal.getLabel()).append("\n");
        }
        sb.append("KV curiosity=").append(kv.get("curiosity"))
          .append(" risk=").append(kv.get("riskTolerance"))
          .append(" gossip=").append(kv.get("gossip")).append("\n");
        return sb.toString();
    }

    /** Apply an SLM-chosen action to the body. */
    private void applyAction(BehaviorTree.Action action, List<Room> rooms) {
        switch (action) {
            case WALK_TO_ROOM -> walkTo(pickDestination(rooms));
            case READ_BOOK -> {
                // Snapshot once: a concurrent book removal could throw between
                // isEmpty / size / get calls on the live list (issue #12)
                java.util.List<com.mindpalace.world.Book> booksSnap2 = currentRoom == null ? null : new java.util.ArrayList<>(currentRoom.getBooks());
                if (booksSnap2 != null && !booksSnap2.isEmpty()) {
                    currentBook = booksSnap2.get(rand.nextInt(booksSnap2.size()));
                    state = State.READING;
                    stateTimer = 3f;
                }
            }
            case PLACE_BOOK -> {
                // Explorer places a book (generated code) in the current room
                if (role == Role.EXPLORER && currentRoom != null) {
                    state = State.PLACING;
                    stateTimer = 2f;
                } else {
                    state = State.IDLE;
                    stateTimer = 2f;
                }
            }
            case CARRY_CRYSTAL -> {
                state = State.CARRYING;
                stateTimer = 6f;
            }
            case MARK_RISK -> {
                state = State.MARKING;
                stateTimer = 2f;
            }
            case GOSSIP -> {
                state = State.GOSSIPING;
                stateTimer = 1.5f;
            }
            default -> {
                state = State.IDLE;
                stateTimer = 2f;
            }
        }
    }

    private Room pickDestination(List<Room> all) {
        Hallway here = hallwayHere();
        List<Room> rooms = new ArrayList<>(); // #467: only this floor can be walked to
        for (Room r : all) if (here == null || r.getFloor() == here.getFloor()) rooms.add(r);
        if (rooms.isEmpty()) return null;
        // Explorer: wander toward rooms it's curious about (KV curiosity)
        // Critic: patrol — walk to adjacent rooms (KG neighbors)
        if (role == Role.CRITIC && currentRoom != null) {
            List<Room> nbrs = kg.neighbors(currentRoom);
            if (!nbrs.isEmpty() && kv.roll("wanderlust")) {
                return nbrs.get(rand.nextInt(nbrs.size()));
            }
        }
        // District clustering: prefer same district (KG)
        if (currentRoom != null && kv.roll("focus")) {
            String wing = kg.districtOf(currentRoom);
            List<Room> same = new ArrayList<>();
            for (Room r : rooms) if (r != currentRoom && wing.equals(kg.districtOf(r))) same.add(r);
            if (!same.isEmpty()) return same.get(rand.nextInt(same.size()));
        }
        // Fallback: random room
        return rooms.get(rand.nextInt(rooms.size()));
    }

    /** Pick up a TODO crystal (Explorer carries tasks between rooms). */
    public void pickUpCrystal(TodoCrystal c) {
        if (role != Role.EXPLORER || carriedCrystal != null) return;
        carriedCrystal = c;
        c.setCarried(true, name);
        state = State.CARRYING;
        stateTimer = 6f;
    }

    /** Drop the carried crystal in the current room. */
    public TodoCrystal dropCrystal() {
        TodoCrystal c = carriedCrystal;
        if (c != null) {
            c.setCarried(false, null);
            if (currentRoom != null && currentRoom.getRoomCenter() != null) {
                c.setPosition(new Vector3f(currentRoom.getRoomCenter()).add(0, 0.2f, 0));
            }
            carriedCrystal = null;
        }
        return c;
    }

    /** Add a gossip line (spread between agents). */
    public void gossip(String line) {
        gossipLog.add(line);
        if (gossipLog.size() > 20) gossipLog.remove(0);
    }

    /** Attract this agent toward a newly-appeared room (curiosity-driven). */
    public void attractTo(Room room) {
        if (room == null || room.getRoomCenter() == null) return;
        // Only move if curious enough (KV-driven) — otherwise keep current path
        if (!kv.roll("curiosity")) return;
        walkTo(room);
    }

    public String getLatestGossip() {
        return gossipLog.isEmpty() ? null : gossipLog.get(gossipLog.size() - 1);
    }

    /** The SLM's most recent reasoning (why it chose its last action). */
    public String getLastReason() {
        return brain != null ? brain.getLastReason() : null;
    }

    /** Consume the SLM's latest reasoning (returns + clears, for chat surfacing). */
    public String consumeReason() {
        if (brain == null) return null;
        String r = brain.getLastReason();
        if (r == null || r.isEmpty()) return null;
        brain.clearReason();
        return r;
    }

    // ── Getters ──
    public String getName() { return name; }
    public Role getRole() { return role; }
    public Sex getSex() { return sex; }
    public AvatarDescriptor getAvatar() { return avatar; }
    public void setAvatar(AvatarDescriptor a) { this.avatar = a; }
    public KVTree getKV() { return kv; }
    public Vector3f getPosition() { return position; }
    public void setPosition(Vector3f p) { this.position = new Vector3f(p); }
    public State getState() { return state; }
    /** True while the body should be moving (the stuck watchdog only looks then). */
    public boolean isWalking() { return state == State.WALKING || state == State.CARRYING; }
    public Room getCurrentRoom() { return currentRoom; }
    public Book getCurrentBook() { return currentBook; }
    public TodoCrystal getCarriedCrystal() { return carriedCrystal; }
    public float getBobPhase() { return bobPhase; }
    public Vector3f getFacing() { return facing; }

    /** Distinct per-agent body color palette (bright + a few muted) — B3. */
    private static final int[] BODY_PALETTE = {
        com.mindpalace.render.Renderer.TEX_NEON_CYAN,
        com.mindpalace.render.Renderer.TEX_NEON_PINK,
        com.mindpalace.render.Renderer.TEX_NEON_GREEN,
        com.mindpalace.render.Renderer.TEX_NEON_AMBER,
        com.mindpalace.render.Renderer.TEX_BOOK_BLUE,
        com.mindpalace.render.Renderer.TEX_BOOK_YELLOW,
        com.mindpalace.render.Renderer.TEX_BOOK_ORANGE,
        com.mindpalace.render.Renderer.TEX_BOOK_RED,
    };

    /** Distinct per-agent body color — deterministic hash of the name (B3). */
    public int getBodyTexture() {
        return BODY_PALETTE[Math.floorMod(name.hashCode(), BODY_PALETTE.length)];
    }

    /** Role accent (visor + label): Explorer cyan, Critic amber. */
    public int getRoleTexture() {
        return role == Role.EXPLORER ? com.mindpalace.render.Renderer.TEX_NEON_CYAN
                                     : com.mindpalace.render.Renderer.TEX_NEON_AMBER;
    }
}
