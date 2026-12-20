package io.globex.commerce.events;

public record Event(String eventId,String type,String aggregateId) { }
